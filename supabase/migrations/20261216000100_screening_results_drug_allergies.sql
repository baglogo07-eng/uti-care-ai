begin;

-- NULL identifies historical encounters and profiles with no recorded answer.
alter table public.encounters add column drug_allergies jsonb;
alter table public.patient_profiles add column drug_allergies jsonb;
alter table u_screen_private.visit_reviews add column drug_allergies jsonb;

create function u_screen_private.valid_drug_allergies(value jsonb)
returns boolean language sql immutable set search_path = '' as $$
    select case
        when jsonb_typeof(value) is distinct from 'object'
            or jsonb_typeof(value->'medications') is distinct from 'array' then false
        when value->>'status' in ('nkda', 'unknown') then jsonb_array_length(value->'medications') = 0
        when value->>'status' = 'known' then jsonb_array_length(value->'medications') between 1 and 20
            and not exists (
                select 1 from jsonb_array_elements(value->'medications') as medication(name)
                where jsonb_typeof(name) <> 'string' or char_length(btrim(name #>> '{}')) not between 1 and 150
            )
        else false
    end;
$$;

-- Profile writes by authenticated owners also obey the same structured constraints.
grant execute on function u_screen_private.valid_drug_allergies(jsonb) to authenticated, service_role;
alter table public.patient_profiles add constraint patient_profile_drug_allergies_valid check (
    drug_allergies is null or (u_screen_private.valid_drug_allergies(drug_allergies)
                               and drug_allergies - array['status', 'medications'] = '{}'::jsonb)
);

create function public.start_patient_encounter(p_request_id uuid, p_first_name text, p_last_name text,
    p_age integer, p_sex_assigned_at_birth text, p_drug_allergies jsonb)
returns table (encounter_id uuid, visit_status text, screening_status text, symptoms_complete boolean)
language plpgsql security definer set search_path = '' as $$
declare
    started record;
    owner_id uuid := u_screen_private.current_patient_id();
begin
    if owner_id is null then raise exception 'Patient authentication required' using errcode = '42501'; end if;
    if not u_screen_private.valid_drug_allergies(p_drug_allergies)
        or p_drug_allergies - array['status', 'medications'] <> '{}'::jsonb then
        raise exception 'Invalid drug allergy information' using errcode = '22023';
    end if;
    select * into started from public.start_patient_encounter(
        p_request_id, p_first_name, p_last_name, p_age, p_sex_assigned_at_birth);
    update public.encounters e set drug_allergies = p_drug_allergies
    where e.encounter_id = started.encounter_id and e.patient_user_id = owner_id
        and e.visit_status = 'in_progress' and e.drug_allergies is null;
    if found then
        update public.patient_profiles set drug_allergies = p_drug_allergies where user_id = owner_id;
    end if;
    return query select started.encounter_id, started.visit_status, started.screening_status, started.symptoms_complete;
end;
$$;

create function public.start_guest_screening(p_request_id uuid, p_first_name text, p_last_name text,
    p_age integer, p_sex_assigned_at_birth text, p_drug_allergies jsonb)
returns uuid language plpgsql set search_path = '' as $$
declare
    started uuid;
begin
    if not u_screen_private.valid_drug_allergies(p_drug_allergies)
        or p_drug_allergies - array['status', 'medications'] <> '{}'::jsonb then
        raise exception 'Invalid drug allergy information' using errcode = '22023';
    end if;
    started := public.start_guest_screening(p_request_id, p_first_name, p_last_name, p_age, p_sex_assigned_at_birth);
    update public.encounters set drug_allergies = p_drug_allergies
    where encounter_id = started and patient_user_id is null and visit_status = 'in_progress' and drug_allergies is null;
    return started;
end;
$$;

revoke execute on function public.start_patient_encounter(uuid, text, text, integer, text) from authenticated;
revoke all on function public.start_patient_encounter(uuid, text, text, integer, text, jsonb),
    public.start_guest_screening(uuid, text, text, integer, text, jsonb) from public, anon, authenticated, service_role;
grant execute on function public.start_patient_encounter(uuid, text, text, integer, text, jsonb) to authenticated;
grant execute on function public.start_guest_screening(uuid, text, text, integer, text, jsonb) to service_role;

create table u_screen_private.visit_allergy_revisions (
    revision_id uuid primary key,
    encounter_id uuid not null references public.encounters(encounter_id) on delete cascade,
    clinician_user_id uuid not null,
    recorded_at timestamptz not null default now(),
    drug_allergies jsonb not null
);
alter table u_screen_private.visit_allergy_revisions enable row level security;
revoke all on u_screen_private.visit_allergy_revisions from public, anon, authenticated, service_role;

create function public.save_clinician_visit_review(p_encounter_id uuid, p_decision text,
    p_edited_note jsonb, p_patient_summary text, p_prescription jsonb, p_patient_directions text, p_drug_allergies jsonb)
returns uuid language plpgsql security definer set search_path = '' as $$
declare
    saved_revision uuid;
begin
    if not u_screen_private.valid_drug_allergies(p_drug_allergies)
        or jsonb_typeof(p_drug_allergies->'verified') is distinct from 'boolean'
        or p_drug_allergies - array['status', 'medications', 'verified'] <> '{}'::jsonb then
        raise exception 'Document a drug allergy status before saving' using errcode = '22023';
    end if;
    saved_revision := public.save_clinician_visit_review(p_encounter_id, p_decision, p_edited_note,
        p_patient_summary, p_prescription, p_patient_directions);
    update u_screen_private.visit_reviews set drug_allergies = p_drug_allergies
    where encounter_id = p_encounter_id and revision_id = saved_revision;
    insert into u_screen_private.visit_allergy_revisions (revision_id, encounter_id, clinician_user_id, drug_allergies)
    values (saved_revision, p_encounter_id, auth.uid(), p_drug_allergies);
    insert into u_screen_private.visit_audit_events (encounter_id, actor_user_id, action, subject_id)
    values (p_encounter_id, auth.uid(), 'visit_allergies_documented', saved_revision);
    return saved_revision;
end;
$$;

create function public.approve_clinician_visit_review(p_encounter_id uuid, p_revision_id uuid,
    p_approved boolean, p_allergies_reviewed boolean)
returns boolean language plpgsql security definer set search_path = '' as $$
declare
    review u_screen_private.visit_reviews%rowtype;
begin
    if p_approved is distinct from true or not u_screen_private.can_review_visit(p_encounter_id) then
        raise exception 'Approval is unavailable' using errcode = '42501';
    end if;
    perform 1 from public.encounters where encounter_id = p_encounter_id for update;
    select * into review from u_screen_private.visit_reviews r
    where r.encounter_id = p_encounter_id and r.revision_id = p_revision_id and r.reviewer_id = auth.uid();
    if not found then raise exception 'Review the latest saved changes before approving' using errcode = '22023'; end if;
    if review.approved_at is not null then
        return public.approve_clinician_visit_review(p_encounter_id, p_revision_id, p_approved);
    end if;
    if not u_screen_private.valid_drug_allergies(review.drug_allergies) then
        raise exception 'Document drug allergies before approving' using errcode = '22023';
    end if;
    if review.decision = 'simulated_prescription' and p_allergies_reviewed is distinct from true then
        raise exception 'Acknowledge the drug allergy review before approving' using errcode = '22023';
    end if;
    perform public.approve_clinician_visit_review(p_encounter_id, p_revision_id, p_approved);
    if review.decision = 'simulated_prescription' then
        insert into u_screen_private.visit_audit_events (encounter_id, actor_user_id, action, subject_id)
        values (p_encounter_id, auth.uid(), 'visit_allergies_reviewed', p_revision_id);
    end if;
    return true;
end;
$$;

revoke execute on function public.save_clinician_visit_review(uuid, text, jsonb, text, jsonb, text),
    public.approve_clinician_visit_review(uuid, uuid, boolean) from authenticated;
revoke all on function public.save_clinician_visit_review(uuid, text, jsonb, text, jsonb, text, jsonb),
    public.approve_clinician_visit_review(uuid, uuid, boolean, boolean) from public, anon, authenticated, service_role;
grant execute on function public.save_clinician_visit_review(uuid, text, jsonb, text, jsonb, text, jsonb),
    public.approve_clinician_visit_review(uuid, uuid, boolean, boolean) to authenticated;

create function public.patient_screening_results(p_encounter_id uuid)
returns jsonb language sql stable security definer set search_path = '' as $$
    select jsonb_build_object('created_at', e.created_at, 'reason', e.visit_reason,
        'status', e.visit_status, 'safety', u_screen_private.visit_safety(e.encounter_id),
        'approved_visit', public.patient_approved_visit(e.encounter_id))
    from public.encounters e
    where e.encounter_id = p_encounter_id and e.patient_user_id = u_screen_private.current_patient_id();
$$;
revoke all on function public.patient_screening_results(uuid) from public, anon, authenticated, service_role;
grant execute on function public.patient_screening_results(uuid) to authenticated;

create or replace function public.clinician_visit_review(p_encounter_id uuid)
returns jsonb language plpgsql stable security definer set search_path = '' as $$
begin
    if not u_screen_private.can_review_visit(p_encounter_id) then
        raise exception 'Visit review is unavailable' using errcode = '42501';
    end if;
    return jsonb_build_object(
        'safety', u_screen_private.visit_safety(p_encounter_id),
        'drug_allergies', (select e.drug_allergies from public.encounters e where e.encounter_id = p_encounter_id),
        'notification', (select jsonb_build_object('sent_at', a.created_at, 'read_at', m.recipient_read_at)
            from u_screen_private.visit_audit_events a
            join u_screen_private.visit_messages m on m.message_id = a.subject_id and m.encounter_id = a.encounter_id
            where a.encounter_id = p_encounter_id and a.action = 'visit_decision_sent'
            order by a.created_at desc limit 1),
        'review', (select to_jsonb(r) from u_screen_private.visit_reviews r where r.encounter_id = p_encounter_id),
        'ai_note', (select jsonb_build_object('chief_complaint', n.chief_complaint, 'hpi', n.hpi,
                    'relevant_history', n.relevant_history, 'objective', n.objective,
                    'assessment', n.assessment, 'plan', n.plan)
                    from public.soap_notes n where n.encounter_id = p_encounter_id
                    order by n.created_at desc, n.note_id desc limit 1)
    );
end;
$$;

create or replace function public.screening_progress(p_encounter_id uuid)
returns jsonb language sql stable set search_path = '' as $$
    select jsonb_build_object(
        'owner', e.patient_user_id, 'encounter_id', e.encounter_id,
        'drafts', e.screening_drafts, 'drug_allergies', e.drug_allergies,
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

create or replace function public.save_owned_screening_step(p_encounter_id uuid, p_step text, p_data jsonb, p_expected_owner uuid)
returns boolean language plpgsql set search_path = '' as $$
declare
    saved boolean;
begin
    perform 1 from public.encounters e
    where e.encounter_id = p_encounter_id and e.patient_user_id is not distinct from p_expected_owner
    for update;
    if not found then return false; end if;
    if p_step = 'intake' and not u_screen_private.valid_drug_allergies(p_data->'drug_allergies') then
        raise exception 'Invalid drug allergy information' using errcode = '22023';
    end if;
    saved := public.save_screening_step(p_encounter_id, p_step, p_data);
    if saved and p_step = 'intake' then
        update public.encounters set drug_allergies = p_data->'drug_allergies'
        where encounter_id = p_encounter_id;
    end if;
    return saved;
end;
$$;

notify pgrst, 'reload schema';
commit;
