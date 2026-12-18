-- Persist workflow drafts and transcript events. Service-only RPCs load progress and claim
-- and finalize submission under an encounter lock.

begin;

alter table public.encounters add column guest_intake_request_id uuid unique;
alter table public.encounters add column screening_drafts jsonb not null default '{}';
alter table public.interview_messages add column source_event_id text;
alter table public.interview_messages add unique (encounter_id, source_event_id, role);

create table u_screen_private.screening_submission_claims (
    encounter_id uuid primary key references public.encounters (encounter_id) on delete cascade,
    claim_id uuid not null default gen_random_uuid(),
    created_at timestamptz not null default now()
);
revoke all on u_screen_private.screening_submission_claims from public, anon, authenticated;
alter table u_screen_private.screening_submission_claims enable row level security;

create or replace function u_screen_private.update_patient_visit_status()
returns trigger language plpgsql set search_path = '' as $$
begin
    update public.encounters set visit_status = tg_argv[0]
    where encounter_id = new.encounter_id and visit_status = 'in_progress';
    return new;
end;
$$;

-- The Flask server checks the authenticated owner or signed guest session before using this RPC.
create function public.screening_progress(p_encounter_id uuid)
returns jsonb language sql stable set search_path = '' as $$
    select jsonb_build_object(
        'owner', e.patient_user_id, 'encounter_id', e.encounter_id,
        'drafts', e.screening_drafts,
        'intake', jsonb_build_object('first_name', e.first_name, 'last_name', e.last_name, 'age', e.patient_age),
        'safety', (select to_jsonb(s) - 'encounter_id' - 'safety_screenid' - 'created_at'
                   from public.safety_screenings s where s.encounter_id = e.encounter_id
                   order by case s.status when 'EMERGENCY' then 0 when 'URGENT' then 1 else 2 end,
                            s.created_at desc, s.safety_screenid desc limit 1),
        'symptoms', (select jsonb_build_object('dysuria', u.dysuria, 'nocturia', u.nocturia, 'cloudy_urine', u.cloudy_urine)
                     from public.uti_symptoms u where u.encounter_id = e.encounter_id
                     order by u.created_at desc, u.symptom_id desc limit 1),
        'interview_started', exists (select 1 from public.interview_messages m
                 where m.encounter_id = e.encounter_id and m.role = 'user' and btrim(m.content) <> ''),
        'submitted', e.visit_status = 'submitted'
            or exists (select 1 from public.soap_notes n where n.encounter_id = e.encounter_id),
        'stopped', e.visit_status = 'screening_stopped'
            or exists (select 1 from public.safety_screenings s where s.encounter_id = e.encounter_id
                       and s.status in ('URGENT', 'EMERGENCY'))
    )
    from public.encounters e where e.encounter_id = p_encounter_id;
$$;

create function public.start_guest_screening(p_request_id uuid, p_first_name text, p_last_name text, p_age integer)
returns uuid language plpgsql set search_path = '' as $$
declare
    v_encounter_id uuid;
    v_patient_id uuid;
begin
    if p_request_id is null or p_age is null or p_age not between 18 and 64
        or coalesce(char_length(btrim(p_first_name)), 0) not between 1 and 200
        or coalesce(char_length(btrim(p_last_name)), 0) not between 1 and 200 then
        raise exception 'Invalid intake';
    end if;
    perform pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended('guest:' || p_request_id::text, 0));
    select e.encounter_id into v_encounter_id from public.encounters e
    where e.guest_intake_request_id = p_request_id;
    if v_encounter_id is null then
        insert into public.patient_id (first_name, last_name, patient_age)
        values (p_first_name, p_last_name, p_age) returning patient_id into v_patient_id;
        insert into public.encounters (patient_id, first_name, last_name, patient_age, guest_intake_request_id)
        values (v_patient_id, p_first_name, p_last_name, p_age, p_request_id)
        returning encounter_id into v_encounter_id;
    end if;
    return v_encounter_id;
end;
$$;

create function public.save_screening_step(p_encounter_id uuid, p_step text, p_data jsonb)
returns boolean language plpgsql set search_path = '' as $$
declare
    progress jsonb;
    v_patient_id uuid;
begin
    select patient_id into v_patient_id from public.encounters
    where encounter_id = p_encounter_id for update;
    progress := public.screening_progress(p_encounter_id);
    if progress is null or (progress->>'stopped')::boolean or (progress->>'submitted')::boolean then
        return false;
    end if;

    -- A new safety stop takes precedence over any in-flight note generation.
    if p_step = 'safety' and p_data->>'status' in ('URGENT', 'EMERGENCY') then
        delete from u_screen_private.screening_submission_claims where encounter_id = p_encounter_id;
    elsif exists (select 1 from u_screen_private.screening_submission_claims c
                 where c.encounter_id = p_encounter_id and c.created_at > now() - interval '5 minutes') then
        return false;
    end if;

    if p_step in ('draft_safety', 'draft_symptoms') then
        update public.encounters set screening_drafts = jsonb_set(screening_drafts, array[p_step], p_data)
        where encounter_id = p_encounter_id;
    elsif p_step = 'intake' then
        update public.patient_id
        set first_name = p_data->>'first_name', last_name = p_data->>'last_name', patient_age = (p_data->>'age')::integer
        where patient_id = v_patient_id;
        update public.encounters
        set first_name = p_data->>'first_name', last_name = p_data->>'last_name', patient_age = (p_data->>'age')::integer
        where encounter_id = p_encounter_id;
    elsif p_step = 'safety' then
        update public.encounters set screening_drafts = screening_drafts - 'draft_safety'
        where encounter_id = p_encounter_id;
        if progress->'safety' = p_data then return true; end if;
        insert into public.safety_screenings (encounter_id, confusion, collapse, breathing_difficulty,
            fever, flank_pain, vomiting, retention, pelvic_pain, status)
        select p_encounter_id, a.confusion, a.collapse, a.breathing_difficulty,
            a.fever, a.flank_pain, a.vomiting, a.retention, a.pelvic_pain, a.status
        from jsonb_to_record(p_data) as a(confusion boolean, collapse boolean, breathing_difficulty boolean,
            fever boolean, flank_pain boolean, vomiting boolean, retention boolean, pelvic_pain boolean, status text);
    elsif p_step = 'symptoms' and (progress->'safety'->>'status') = 'CONTINUE'
        and not (progress->'drafts' ? 'draft_safety') then
        update public.encounters set screening_drafts = screening_drafts - 'draft_symptoms'
        where encounter_id = p_encounter_id;
        if progress->'symptoms' = p_data then return true; end if;
        insert into public.uti_symptoms (encounter_id, dysuria, nocturia, cloudy_urine)
        select p_encounter_id, a.dysuria, a.nocturia, a.cloudy_urine
        from jsonb_to_record(p_data) as a(dysuria boolean, nocturia boolean, cloudy_urine boolean);
    elsif p_step = 'messages' and (progress->'safety'->>'status') = 'CONTINUE'
        and not (progress->'drafts' ?| array['draft_safety', 'draft_symptoms'])
        and progress->>'symptoms' is not null then
        insert into public.interview_messages (encounter_id, source_event_id, role, content)
        select p_encounter_id, m.source_event_id, m.role, m.content
        from jsonb_to_recordset(p_data) as m(source_event_id text, role text, content text)
        on conflict (encounter_id, source_event_id, role) do nothing;
    else
        return false;
    end if;
    return true;
end;
$$;

create function public.claim_screening_submission(p_encounter_id uuid)
returns jsonb language plpgsql set search_path = '' as $$
declare
    progress jsonb;
    claim uuid;
begin
    perform 1 from public.encounters where encounter_id = p_encounter_id for update;
    progress := public.screening_progress(p_encounter_id);
    if progress is null or (progress->>'stopped')::boolean then
        return jsonb_build_object('status', 'blocked');
    elsif (progress->>'submitted')::boolean then
        return jsonb_build_object('status', 'submitted');
    elsif (progress->'safety'->>'status') is distinct from 'CONTINUE'
        or (progress->'drafts' ?| array['draft_safety', 'draft_symptoms'])
        or progress->>'symptoms' is null or not (progress->>'interview_started')::boolean then
        return jsonb_build_object('status', 'blocked');
    end if;

    delete from u_screen_private.screening_submission_claims
    where encounter_id = p_encounter_id and created_at <= now() - interval '5 minutes';
    insert into u_screen_private.screening_submission_claims (encounter_id)
    values (p_encounter_id) on conflict (encounter_id) do nothing returning claim_id into claim;
    if claim is null then return jsonb_build_object('status', 'pending'); end if;
    return jsonb_build_object('status', 'claimed', 'claim_id', claim);
end;
$$;

create function public.finish_screening_submission(p_encounter_id uuid, p_claim_id uuid, p_note jsonb)
returns boolean language plpgsql set search_path = '' as $$
declare
    progress jsonb;
begin
    perform 1 from public.encounters where encounter_id = p_encounter_id for update;
    delete from u_screen_private.screening_submission_claims
    where encounter_id = p_encounter_id and claim_id = p_claim_id;
    if not found then return false; end if;
    if p_note is null then return true; end if;

    progress := public.screening_progress(p_encounter_id);
    if progress is null or (progress->>'stopped')::boolean then return false; end if;
    if (progress->>'submitted')::boolean then return true; end if;
    insert into public.soap_notes (encounter_id, chief_complaint, hpi, relevant_history, objective,
        assessment, plan, review_status)
    select p_encounter_id, n.chief_complaint, n.hpi, n.relevant_history, n.objective, n.assessment, n.plan, 'pending'
    from jsonb_to_record(p_note) as n(chief_complaint text, hpi text, relevant_history text, objective text,
        assessment text, plan text);
    return true;
end;
$$;

grant usage on schema u_screen_private to service_role;
grant select, insert, delete on u_screen_private.screening_submission_claims to service_role;
revoke all on function public.screening_progress(uuid), public.start_guest_screening(uuid, text, text, integer),
    public.save_screening_step(uuid, text, jsonb), public.claim_screening_submission(uuid),
    public.finish_screening_submission(uuid, uuid, jsonb) from public, anon, authenticated;
grant execute on function public.screening_progress(uuid), public.start_guest_screening(uuid, text, text, integer),
    public.save_screening_step(uuid, text, jsonb), public.claim_screening_submission(uuid),
    public.finish_screening_submission(uuid, uuid, jsonb) to service_role;

notify pgrst, 'reload schema';
commit;
