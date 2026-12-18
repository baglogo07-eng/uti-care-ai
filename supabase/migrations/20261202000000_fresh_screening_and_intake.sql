-- Replace earlier visit reuse with form-key idempotency. Store the new intake demographic
-- field and enforce screening progression.

begin;

-- Existing encounters keep an unknown (NULL) answer.
alter table public.encounters add column sex_assigned_at_birth text
    check (sex_assigned_at_birth in ('male', 'female', 'prefer_not_to_answer'));
drop index public.encounters_one_open_patient_visit_idx;
create index encounters_unfinished_patient_idx on public.encounters (patient_user_id, encounter_id)
    where visit_status = 'in_progress';

create function public.start_patient_encounter(
    p_request_id uuid, p_first_name text, p_last_name text, p_age integer,
    p_sex_assigned_at_birth text
)
returns table (
    encounter_id uuid, visit_status text, screening_status text, symptoms_complete boolean
)
language plpgsql
security definer
set search_path = ''
as $$
declare
    v_user_id uuid := u_screen_private.current_patient_id();
    v_patient_id uuid;
    v_encounter_id uuid;
begin
    if v_user_id is null then
        raise exception 'Patient authentication required' using errcode = '42501';
    end if;

    if p_request_id is null or p_age is null or p_age not between 18 and 64
        or coalesce(p_sex_assigned_at_birth, '') not in ('male', 'female', 'prefer_not_to_answer')
        or coalesce(char_length(btrim(p_first_name)), 0) not between 1 and 200
        or coalesce(char_length(btrim(p_last_name)), 0) not between 1 and 200
    then
        raise exception 'Invalid intake information' using errcode = '22023';
    end if;

    -- Serialize intake requests for this account, including concurrent tabs.
    perform pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(v_user_id::text, 0));

    select r.encounter_id into v_encounter_id
    from u_screen_private.patient_intake_requests as r
    where r.patient_user_id = v_user_id and r.request_id = p_request_id;

    if v_encounter_id is null then
        insert into public.patient_id as p (first_name, last_name, patient_age)
        values (btrim(p_first_name), btrim(p_last_name), p_age)
        returning p.patient_id into v_patient_id;

        insert into public.encounters as e
            (patient_id, patient_user_id, first_name, last_name, patient_age, sex_assigned_at_birth)
        values (v_patient_id, v_user_id, btrim(p_first_name), btrim(p_last_name), p_age, p_sex_assigned_at_birth)
        returning e.encounter_id into v_encounter_id;

        insert into u_screen_private.patient_intake_requests (patient_user_id, request_id, encounter_id)
        values (v_user_id, p_request_id, v_encounter_id);
    end if;

    return query
    select e.encounter_id, e.visit_status,
        (
            select s.status from public.safety_screenings as s
            where s.encounter_id = e.encounter_id
            order by s.created_at desc, s.safety_screenid desc limit 1
        ),
        exists (select 1 from public.uti_symptoms as u where u.encounter_id = e.encounter_id)
    from public.encounters as e
    where e.encounter_id = v_encounter_id and e.patient_user_id = v_user_id;
end;
$$;
create function public.start_guest_screening(p_request_id uuid, p_first_name text, p_last_name text,
    p_age integer, p_sex_assigned_at_birth text)
returns uuid language plpgsql set search_path = '' as $$
declare
    v_encounter_id uuid;
    v_patient_id uuid;
begin
    if p_request_id is null or p_age is null or p_age not between 18 and 64
        or coalesce(p_sex_assigned_at_birth, '') not in ('male', 'female', 'prefer_not_to_answer')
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
        insert into public.encounters (patient_id, first_name, last_name, patient_age, guest_intake_request_id, sex_assigned_at_birth)
        values (v_patient_id, p_first_name, p_last_name, p_age, p_request_id, p_sex_assigned_at_birth)
        returning encounter_id into v_encounter_id;
    end if;
    return v_encounter_id;
end;
$$;

create or replace function public.screening_progress(p_encounter_id uuid)
returns jsonb language sql stable set search_path = '' as $$
    select jsonb_build_object(
        'owner', e.patient_user_id, 'encounter_id', e.encounter_id,
        'drafts', e.screening_drafts,
        'intake', jsonb_build_object('first_name', e.first_name, 'last_name', e.last_name, 'age', e.patient_age,
            'sex_assigned_at_birth', e.sex_assigned_at_birth),
        'safety', (select to_jsonb(s) - 'encounter_id' - 'safety_screenid' - 'created_at'
                   from public.safety_screenings s where s.encounter_id = e.encounter_id
                   order by case s.status when 'EMERGENCY' then 0 when 'URGENT' then 1 else 2 end,
                            s.created_at desc, s.safety_screenid desc limit 1),
        'symptoms', (select jsonb_build_object('dysuria', u.dysuria, 'nocturia', u.nocturia, 'cloudy_urine', u.cloudy_urine)
                     from public.uti_symptoms u where u.encounter_id = e.encounter_id
                     order by u.created_at desc, u.symptom_id desc limit 1),
        'interview_started', exists (select 1 from public.interview_messages m
                 where m.encounter_id = e.encounter_id and m.role = 'user' and btrim(m.content) <> ''),
        'submitted', e.visit_status in ('submitted', 'awaiting_patient', 'completed')
            or exists (select 1 from public.soap_notes n where n.encounter_id = e.encounter_id),
        'stopped', e.visit_status = 'screening_stopped'
            or exists (select 1 from public.safety_screenings s where s.encounter_id = e.encounter_id
                       and s.status in ('URGENT', 'EMERGENCY'))
    )
    from public.encounters e where e.encounter_id = p_encounter_id;
$$;

create or replace function public.save_screening_step(p_encounter_id uuid, p_step text, p_data jsonb)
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
        if coalesce(p_data->>'sex_assigned_at_birth', '') not in ('male', 'female', 'prefer_not_to_answer') then
            raise exception 'Invalid intake answer' using errcode = '22023';
        end if;
        update public.patient_id
        set first_name = p_data->>'first_name', last_name = p_data->>'last_name', patient_age = (p_data->>'age')::integer
        where patient_id = v_patient_id;
        update public.encounters
        set first_name = p_data->>'first_name', last_name = p_data->>'last_name', patient_age = (p_data->>'age')::integer,
            sex_assigned_at_birth = p_data->>'sex_assigned_at_birth'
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

-- Retire the earlier entry points so callers cannot invoke the old reuse behavior.
revoke all on function public.start_patient_encounter(uuid, text, text, integer)
    from public, anon, authenticated, service_role;
revoke all on function public.start_guest_screening(uuid, text, text, integer)
    from public, anon, authenticated, service_role;
revoke all on function public.start_patient_encounter(uuid, text, text, integer, text),
    public.start_guest_screening(uuid, text, text, integer, text)
    from public, anon, authenticated, service_role;
grant execute on function public.start_patient_encounter(uuid, text, text, integer, text) to authenticated;
grant execute on function public.start_guest_screening(uuid, text, text, integer, text) to service_role;

notify pgrst, 'reload schema';
commit;
