-- Introduce revision-bound approval, escalation checks, patient-safe summaries, and thread
-- closure. Later migrations replace parts of this workflow.

begin;

alter table public.encounters drop constraint encounters_visit_status_check;
alter table public.encounters add constraint encounters_visit_status_check
    check (visit_status in ('in_progress', 'screening_stopped', 'submitted', 'awaiting_patient', 'completed'));

create or replace function public.screening_progress(p_encounter_id uuid)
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
        'submitted', e.visit_status in ('submitted', 'awaiting_patient', 'completed')
            or exists (select 1 from public.soap_notes n where n.encounter_id = e.encounter_id),
        'stopped', e.visit_status = 'screening_stopped'
            or exists (select 1 from public.safety_screenings s where s.encounter_id = e.encounter_id
                       and s.status in ('URGENT', 'EMERGENCY'))
    )
    from public.encounters e where e.encounter_id = p_encounter_id;
$$;

create table u_screen_private.fictional_visits (
    encounter_id uuid primary key references public.encounters on delete cascade,
    marked_by uuid not null,
    marked_at timestamptz not null default now()
);

create table u_screen_private.visit_reviews (
    encounter_id uuid primary key references public.encounters on delete cascade,
    revision_id uuid not null default gen_random_uuid(),
    reviewer_id uuid not null,
    decision text not null check (decision in ('no_prescription', 'simulated_prescription', 'escalation')),
    edited_note jsonb not null,
    patient_summary text not null,
    prescription jsonb,
    approved_at timestamptz,
    check ((decision = 'simulated_prescription') = (prescription is not null))
);

alter table u_screen_private.fictional_visits enable row level security;
alter table u_screen_private.visit_reviews enable row level security;
revoke all on u_screen_private.fictional_visits, u_screen_private.visit_reviews
    from public, anon, authenticated, service_role;

-- Guest encounters can be assigned for review. They still cannot use portal messaging.
create or replace function public.assign_encounter_clinician(p_encounter_id uuid, p_clinician_user_id uuid)
returns boolean language plpgsql security definer set search_path = '' as $$
begin
    if u_screen_private.staff_role(auth.uid()) is distinct from 'admin' then
        raise exception 'Visit assignment is unavailable' using errcode = '42501';
    end if;
    perform 1 from public.encounters e where e.encounter_id = p_encounter_id
        and e.visit_status in ('submitted', 'awaiting_patient', 'screening_stopped') for update;
    if not found or u_screen_private.staff_role(auth.uid()) is distinct from 'admin'
        or u_screen_private.staff_role(p_clinician_user_id) is null
        or exists (select 1 from u_screen_private.visit_reviews r
                   where r.encounter_id = p_encounter_id and r.approved_at is not null) then
        raise exception 'Visit assignment is unavailable' using errcode = '42501';
    end if;
    insert into u_screen_private.encounter_clinicians as c (encounter_id, clinician_user_id)
    values (p_encounter_id, p_clinician_user_id) on conflict (encounter_id) do update
        set clinician_user_id = excluded.clinician_user_id, assigned_at = now()
        where c.clinician_user_id <> excluded.clinician_user_id;
    if found then
        insert into u_screen_private.visit_audit_events (encounter_id, actor_user_id, action, subject_id)
        values (p_encounter_id, auth.uid(), 'clinician_assigned', p_clinician_user_id);
    end if;
    return true;
end;
$$;

create function u_screen_private.can_review_visit(p_encounter_id uuid)
returns boolean language sql stable security definer set search_path = '' as $$
    select u_screen_private.staff_role(auth.uid()) is not null and exists (
        select 1 from public.encounters e join u_screen_private.encounter_clinicians c using (encounter_id)
        where e.encounter_id = p_encounter_id and c.clinician_user_id = auth.uid()
            and e.visit_status in ('submitted', 'awaiting_patient', 'screening_stopped', 'completed')
    );
$$;

create function u_screen_private.visit_safety(p_encounter_id uuid)
returns text language sql stable set search_path = '' as $$
    select coalesce(
        (select s.status from public.safety_screenings s
         where s.encounter_id = e.encounter_id and s.status in ('URGENT', 'EMERGENCY')
         order by case when s.status = 'EMERGENCY' then 0 else 1 end limit 1),
        case when e.visit_status = 'screening_stopped' then 'ESCALATION_REQUIRED' end,
        (select s.status from public.safety_screenings s where s.encounter_id = e.encounter_id
         order by s.created_at desc, s.safety_screenid desc limit 1),
        'UNVERIFIED'
    )
    from public.encounters e where e.encounter_id = p_encounter_id;
$$;

create function u_screen_private.check_visit_decision(p_encounter_id uuid, p_decision text)
returns void language plpgsql stable set search_path = '' as $$
declare
    safety text := u_screen_private.visit_safety(p_encounter_id);
begin
    if p_decision is null or not (
        (safety = 'CONTINUE' and p_decision in ('no_prescription', 'simulated_prescription'))
        or (safety in ('URGENT', 'EMERGENCY', 'ESCALATION_REQUIRED') and p_decision = 'escalation')
    ) then
        raise exception 'This decision is unavailable for the recorded safety outcome' using errcode = '22023';
    end if;
    if p_decision = 'simulated_prescription' and not exists (
        select 1 from u_screen_private.fictional_visits f where f.encounter_id = p_encounter_id
    ) then
        raise exception 'Only designated fictional encounters support simulated prescriptions' using errcode = '22023';
    end if;
end;
$$;

create function public.mark_fictional_visit(p_encounter_id uuid, p_confirmed boolean)
returns boolean language plpgsql security definer set search_path = '' as $$
begin
    perform 1 from public.encounters where encounter_id = p_encounter_id for update;
    if p_confirmed is distinct from true or u_screen_private.staff_role(auth.uid()) is distinct from 'admin'
        or not u_screen_private.can_review_visit(p_encounter_id)
        or u_screen_private.visit_safety(p_encounter_id) is distinct from 'CONTINUE'
        or exists (select 1 from u_screen_private.visit_reviews r
                   where r.encounter_id = p_encounter_id and r.approved_at is not null) then
        raise exception 'Fictional visit designation is unavailable' using errcode = '42501';
    end if;
    insert into u_screen_private.fictional_visits (encounter_id, marked_by)
    values (p_encounter_id, auth.uid()) on conflict do nothing;
    if found then
        insert into u_screen_private.visit_audit_events (encounter_id, actor_user_id, action)
        values (p_encounter_id, auth.uid(), 'fictional_visit_confirmed');
    end if;
    return true;
end;
$$;

create function public.clinician_visit_review(p_encounter_id uuid)
returns jsonb language plpgsql stable security definer set search_path = '' as $$
begin
    if not u_screen_private.can_review_visit(p_encounter_id) then
        raise exception 'Visit review is unavailable' using errcode = '42501';
    end if;
    return jsonb_build_object(
        'safety', u_screen_private.visit_safety(p_encounter_id),
        'fictional', exists (select 1 from u_screen_private.fictional_visits f where f.encounter_id = p_encounter_id),
        'review', (select to_jsonb(r) from u_screen_private.visit_reviews r where r.encounter_id = p_encounter_id),
        'ai_note', (select jsonb_build_object('chief_complaint', n.chief_complaint, 'hpi', n.hpi,
                    'relevant_history', n.relevant_history, 'objective', n.objective,
                    'assessment', n.assessment, 'plan', n.plan)
                    from public.soap_notes n where n.encounter_id = p_encounter_id
                    order by n.created_at desc, n.note_id desc limit 1)
    );
end;
$$;

create function public.save_clinician_visit_review(p_encounter_id uuid, p_decision text,
    p_edited_note jsonb, p_patient_summary text, p_prescription jsonb)
returns uuid language plpgsql security definer set search_path = '' as $$
declare
    revision uuid := gen_random_uuid();
    note_fields text[] := array['chief_complaint', 'hpi', 'relevant_history', 'objective', 'assessment', 'plan'];
    rx_fields text[] := array['item', 'directions'];
begin
    if not u_screen_private.can_review_visit(p_encounter_id) then
        raise exception 'Visit review is unavailable' using errcode = '42501';
    end if;
    perform 1 from public.encounters where encounter_id = p_encounter_id for update;
    if not u_screen_private.can_review_visit(p_encounter_id) then
        raise exception 'Visit review is unavailable' using errcode = '42501';
    end if;
    perform u_screen_private.check_visit_decision(p_encounter_id, p_decision);

    if jsonb_typeof(p_edited_note) is distinct from 'object'
        or (p_edited_note - note_fields) <> '{}'::jsonb
        or exists (select 1 from unnest(note_fields) as f(name)
            where jsonb_typeof(p_edited_note -> f.name) is distinct from 'string'
                or char_length(p_edited_note ->> f.name) > 8000)
        or coalesce(char_length(btrim(p_patient_summary)), 0) not between 1 and 4000 then
        raise exception 'Invalid visit summary or note' using errcode = '22023';
    end if;

    if p_decision = 'simulated_prescription' then
        if jsonb_typeof(p_prescription) is distinct from 'object' or (p_prescription - rx_fields) <> '{}'::jsonb
            or exists (select 1 from unnest(rx_fields) as f(name)
                where jsonb_typeof(p_prescription -> f.name) is distinct from 'string'
                    or coalesce(char_length(btrim(p_prescription ->> f.name)), 0) not between 1 and 1000) then
            raise exception 'Invalid simulated prescription' using errcode = '22023';
        end if;
    elsif p_prescription is not null then
        raise exception 'A prescription was not selected' using errcode = '22023';
    end if;

    insert into u_screen_private.visit_reviews as r
        (encounter_id, revision_id, reviewer_id, decision, edited_note, patient_summary, prescription)
        values (p_encounter_id, revision, auth.uid(), p_decision, p_edited_note, btrim(p_patient_summary), p_prescription)
        on conflict (encounter_id) do update set revision_id = excluded.revision_id, reviewer_id = excluded.reviewer_id,
            decision = excluded.decision, edited_note = excluded.edited_note, patient_summary = excluded.patient_summary,
            prescription = excluded.prescription where r.approved_at is null;
    if not found then raise exception 'Visit is already approved' using errcode = '22023'; end if;
    insert into u_screen_private.visit_audit_events (encounter_id, actor_user_id, action, subject_id)
    values (p_encounter_id, auth.uid(), 'visit_review_saved', revision);
    return revision;
end;
$$;

create function public.approve_clinician_visit_review(p_encounter_id uuid, p_revision_id uuid, p_approved boolean)
returns boolean language plpgsql security definer set search_path = '' as $$
declare
    review u_screen_private.visit_reviews%rowtype;
begin
    if p_approved is distinct from true or not u_screen_private.can_review_visit(p_encounter_id) then
        raise exception 'Approval is unavailable' using errcode = '42501';
    end if;
    perform 1 from public.encounters where encounter_id = p_encounter_id for update;
    if not u_screen_private.can_review_visit(p_encounter_id) then
        raise exception 'Approval is unavailable' using errcode = '42501';
    end if;
    select * into review from u_screen_private.visit_reviews r where r.encounter_id = p_encounter_id;
    if not found or review.revision_id is distinct from p_revision_id or review.reviewer_id <> auth.uid() then
        raise exception 'Review the latest saved changes before approving' using errcode = '22023';
    end if;
    if review.approved_at is not null then return true; end if;
    perform u_screen_private.check_visit_decision(p_encounter_id, review.decision);

    update u_screen_private.visit_reviews set approved_at = now() where encounter_id = p_encounter_id;
    if review.decision = 'escalation' then
        update public.encounters set visit_status = 'screening_stopped' where encounter_id = p_encounter_id;
    else
        update public.encounters set visit_status = 'completed' where encounter_id = p_encounter_id;
    end if;
    insert into u_screen_private.visit_audit_events (encounter_id, actor_user_id, action, subject_id)
    values (p_encounter_id, auth.uid(), 'visit_review_approved', review.revision_id);
    return true;
end;
$$;

create function public.patient_approved_visit(p_encounter_id uuid)
returns jsonb language sql stable security definer set search_path = '' as $$
    select jsonb_build_object('summary', r.patient_summary, 'decision', r.decision,
        'prescription', r.prescription, 'approved_at', r.approved_at)
    from public.encounters e join u_screen_private.visit_reviews r using (encounter_id)
    where e.encounter_id = p_encounter_id and e.patient_user_id = u_screen_private.current_patient_id()
        and r.approved_at is not null;
$$;

create or replace function u_screen_private.can_use_visit_thread(p_encounter_id uuid, p_side text)
returns boolean language sql stable security definer set search_path = '' as $$
    select exists (
        select 1 from public.encounters e where e.encounter_id = p_encounter_id and e.patient_user_id is not null
        and e.visit_status in ('submitted', 'awaiting_patient', 'screening_stopped', 'completed')
        and ((p_side = 'patient' and e.patient_user_id = u_screen_private.current_patient_id())
            or (p_side = 'clinician' and u_screen_private.can_review_visit(p_encounter_id)))
    );
$$;

create or replace function public.visit_message_thread(p_encounter_id uuid, p_side text, p_before uuid default null)
returns jsonb
language plpgsql stable security definer set search_path = '' as $$
declare
    boundary timestamptz;
    visit_status text;
    messages jsonb;
    can_send boolean;
    closed boolean;
begin
    if not u_screen_private.can_use_visit_thread(p_encounter_id, p_side) then
        raise exception 'Visit messages are unavailable' using errcode = '42501';
    end if;
    if p_before is not null then
        select m.created_at into boundary from u_screen_private.visit_messages m
        where m.encounter_id = p_encounter_id and m.message_id = p_before;
        if not found then
            raise exception 'Message page is unavailable' using errcode = '22023';
        end if;
    end if;
    select e.visit_status into visit_status from public.encounters e where e.encounter_id = p_encounter_id;
    select exists (select 1 from u_screen_private.visit_reviews r
                   where r.encounter_id = p_encounter_id and r.approved_at is not null) into closed;
    select not closed and exists (
        select 1 from u_screen_private.encounter_clinicians c
        where c.encounter_id = p_encounter_id and u_screen_private.staff_role(c.clinician_user_id) is not null
    ) into can_send;
    select coalesce(jsonb_agg(to_jsonb(m) order by m.created_at desc, m.message_id desc), '[]'::jsonb)
    into messages
    from (
        select m.message_id, m.sender_role, m.body, m.created_at, m.recipient_read_at
        from u_screen_private.visit_messages m
        where m.encounter_id = p_encounter_id
            and (p_before is null or (m.created_at, m.message_id) < (boundary, p_before))
        order by m.created_at desc, m.message_id desc
        limit 51
    ) m;
    return jsonb_build_object('visit_status', visit_status, 'messages', messages, 'can_send', can_send, 'closed', closed);
end;
$$;

create function u_screen_private.reject_messages_after_review()
returns trigger language plpgsql set search_path = '' as $$
begin
    if exists (select 1 from u_screen_private.visit_reviews r
               where r.encounter_id = new.encounter_id and r.approved_at is not null) then
        raise exception 'This conversation is closed' using errcode = '42501';
    end if;
    return new;
end;
$$;
create trigger reject_messages_after_review before insert on u_screen_private.visit_messages
    for each row execute function u_screen_private.reject_messages_after_review();

revoke all on function u_screen_private.can_review_visit(uuid), u_screen_private.visit_safety(uuid),
    u_screen_private.check_visit_decision(uuid, text), u_screen_private.reject_messages_after_review()
    from public, anon, authenticated, service_role;

revoke all on function public.mark_fictional_visit(uuid, boolean), public.clinician_visit_review(uuid),
    public.save_clinician_visit_review(uuid, text, jsonb, text, jsonb),
    public.approve_clinician_visit_review(uuid, uuid, boolean), public.patient_approved_visit(uuid)
    from public, anon, authenticated, service_role;
grant execute on function public.mark_fictional_visit(uuid, boolean), public.clinician_visit_review(uuid),
    public.save_clinician_visit_review(uuid, text, jsonb, text, jsonb),
    public.approve_clinician_visit_review(uuid, uuid, boolean), public.patient_approved_visit(uuid)
    to authenticated;

notify pgrst, 'reload schema';
commit;
