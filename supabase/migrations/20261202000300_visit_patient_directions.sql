-- Store patient directions separately from prescriptions. Replace the review-save
-- signature and extend the owner-only summary.

begin;

alter table u_screen_private.visit_reviews
    add column patient_directions text not null default ''
    check (char_length(patient_directions) <= 4000);

-- Older saved prescriptions may still include their original instructions.
create or replace function u_screen_private.check_simulated_prescription(p_prescription jsonb)
returns void language plpgsql immutable set search_path = '' as $$
declare
    fields text[] := array['item', 'dose', 'route', 'frequency', 'duration', 'quantity', 'refills'];
begin
    if jsonb_typeof(p_prescription) is distinct from 'object'
        or ((p_prescription - 'directions') - fields) <> '{}'::jsonb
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
drop function public.save_clinician_visit_review(uuid, text, jsonb, text, jsonb);

create or replace function public.save_clinician_visit_review(p_encounter_id uuid, p_decision text,
    p_edited_note jsonb, p_patient_summary text, p_prescription jsonb, p_patient_directions text)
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

    if p_patient_directions is null or char_length(p_patient_directions) > 4000 then
        raise exception 'Invalid patient directions' using errcode = '22023';
    end if;

    if p_decision = 'simulated_prescription' then
        if p_prescription ? 'directions' then
            raise exception 'Use the patient directions field' using errcode = '22023';
        end if;
        perform u_screen_private.check_simulated_prescription(p_prescription);
    elsif p_prescription is not null then
        raise exception 'A prescription was not selected' using errcode = '22023';
    end if;

    insert into u_screen_private.visit_reviews as r
        (encounter_id, revision_id, reviewer_id, decision, edited_note, patient_summary, prescription, patient_directions)
        values (p_encounter_id, revision, auth.uid(), p_decision, p_edited_note, btrim(p_patient_summary), p_prescription, btrim(p_patient_directions))
        on conflict (encounter_id) do update set revision_id = excluded.revision_id, reviewer_id = excluded.reviewer_id,
            decision = excluded.decision, edited_note = excluded.edited_note, patient_summary = excluded.patient_summary,
            prescription = excluded.prescription, patient_directions = excluded.patient_directions
        where r.approved_at is null;
    if not found then raise exception 'Visit is already approved' using errcode = '22023'; end if;
    insert into u_screen_private.visit_audit_events (encounter_id, actor_user_id, action, subject_id)
    values (p_encounter_id, auth.uid(), 'visit_review_saved', revision);
    return revision;
end;
$$;

revoke all on function public.save_clinician_visit_review(uuid, text, jsonb, text, jsonb, text)
    from public, anon, authenticated, service_role;
grant execute on function public.save_clinician_visit_review(uuid, text, jsonb, text, jsonb, text)
    to authenticated;

create or replace function public.patient_approved_visit(p_encounter_id uuid)
returns jsonb language sql stable security definer set search_path = '' as $$
    select jsonb_build_object('summary', r.patient_summary, 'decision', r.decision,
        'directions', r.patient_directions, 'prescription', r.prescription, 'approved_at', r.approved_at)
    from public.encounters e join u_screen_private.visit_reviews r using (encounter_id)
    where e.encounter_id = p_encounter_id and e.patient_user_id = u_screen_private.current_patient_id()
        and r.approved_at is not null;
$$;

notify pgrst, 'reload schema';
commit;
