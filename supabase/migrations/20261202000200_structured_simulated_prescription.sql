-- Validate structured simulated prescriptions at save and approval. Preserve readability
-- of legacy approved records.

begin;

-- Keep approved legacy records readable. Pending legacy drafts must be resaved before signing.
create function u_screen_private.check_simulated_prescription(p_prescription jsonb)
returns void language plpgsql immutable set search_path = '' as $$
declare
    fields text[] := array['item', 'dose', 'route', 'frequency', 'duration', 'quantity', 'refills', 'directions'];
begin
    if jsonb_typeof(p_prescription) is distinct from 'object'
        or (p_prescription - fields) <> '{}'::jsonb
        or exists (select 1 from unnest(fields) as f(name)
            where jsonb_typeof(p_prescription -> f.name) is distinct from 'string'
                or coalesce(char_length(btrim(p_prescription ->> f.name)), 0) not between 1 and 1000)
        or p_prescription ->> 'quantity' !~ '^[0-9]{1,6}$'
        or p_prescription ->> 'quantity' ~ '^0+$'
        or p_prescription ->> 'refills' !~ '^[0-9]{1,3}$' then
        raise exception 'Complete the simulated prescription fields' using errcode = '22023';
    end if;
end;
$$;
revoke all on function u_screen_private.check_simulated_prescription(jsonb)
    from public, anon, authenticated, service_role;

create or replace function public.save_clinician_visit_review(p_encounter_id uuid, p_decision text,
    p_edited_note jsonb, p_patient_summary text, p_prescription jsonb)
returns uuid language plpgsql security definer set search_path = '' as $$
declare
    revision uuid := gen_random_uuid();
    note_fields text[] := array['chief_complaint', 'hpi', 'relevant_history', 'objective', 'assessment', 'plan'];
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
        perform u_screen_private.check_simulated_prescription(p_prescription);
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

create or replace function public.approve_clinician_visit_review(p_encounter_id uuid, p_revision_id uuid, p_approved boolean)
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

    if review.decision = 'simulated_prescription' then
        perform u_screen_private.check_simulated_prescription(review.prescription);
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

notify pgrst, 'reload schema';
commit;
