-- Write portal notification and audit metadata atomically on approval for owned visits.
-- Ordinary threads still close afterward.

begin;

-- Only the approval RPC can populate this marker. Ordinary message sends retain NULL.
alter table u_screen_private.visit_messages
    add column approved_decision text
    check (approved_decision is null or
           (sender_role = 'clinician' and approved_decision in ('simulated_prescription', 'no_prescription', 'escalation')));

create or replace function public.approve_clinician_visit_review(p_encounter_id uuid, p_revision_id uuid, p_approved boolean)
returns boolean language plpgsql security definer set search_path = '' as $$
declare
    review u_screen_private.visit_reviews%rowtype;
    notification_id uuid;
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

    if review.decision = 'simulated_prescription' then
        perform u_screen_private.check_simulated_prescription(review.prescription);
    end if;

    -- Queue the approved summary within this transaction before the thread closes.
    if exists (select 1 from public.encounters e
               where e.encounter_id = p_encounter_id and e.patient_user_id is not null) then
        insert into u_screen_private.visit_messages
            (encounter_id, sender_user_id, sender_role, client_message_id, body, approved_decision)
        values (p_encounter_id, auth.uid(), 'clinician', gen_random_uuid(), review.patient_summary, review.decision)
        returning message_id into notification_id;
        insert into u_screen_private.visit_audit_events (encounter_id, actor_user_id, action, subject_id)
        values (p_encounter_id, auth.uid(), 'visit_decision_sent', notification_id);
    end if;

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
        select m.message_id, m.sender_role, m.body, m.created_at, m.recipient_read_at, m.approved_decision
        from u_screen_private.visit_messages m
        where m.encounter_id = p_encounter_id
            and (p_before is null or (m.created_at, m.message_id) < (boundary, p_before))
        order by m.created_at desc, m.message_id desc
        limit 51
    ) m;
    return jsonb_build_object('visit_status', visit_status, 'messages', messages, 'can_send', can_send, 'closed', closed);
end;
$$;

create or replace function public.clinician_visit_review(p_encounter_id uuid)
returns jsonb language plpgsql stable security definer set search_path = '' as $$
begin
    if not u_screen_private.can_review_visit(p_encounter_id) then
        raise exception 'Visit review is unavailable' using errcode = '42501';
    end if;
    return jsonb_build_object(
        'safety', u_screen_private.visit_safety(p_encounter_id),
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

notify pgrst, 'reload schema';
commit;
