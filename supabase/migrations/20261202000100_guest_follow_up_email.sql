-- Collect guest email during the submission claim. Patient column grants exclude this
-- staff-only contact field.

begin;

-- The existing column-level patient grants intentionally exclude this field.
alter table public.encounters add column guest_follow_up_email text
    check (guest_follow_up_email is null or (
        patient_user_id is null and char_length(guest_follow_up_email) <= 254
        and guest_follow_up_email ~ '^[^[:space:]@]+@[^[:space:]@.]+([.][^[:space:]@.]+)+$'
    ));

drop function public.claim_screening_submission(uuid);

create function public.claim_screening_submission(p_encounter_id uuid, p_guest_email text default null)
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

    if progress->>'owner' is null and (
        p_guest_email is null or char_length(p_guest_email) > 254
        or p_guest_email !~ '^[^[:space:]@]+@[^[:space:]@.]+([.][^[:space:]@.]+)+$'
    ) then
        return jsonb_build_object('status', 'contact_required');
    end if;

    delete from u_screen_private.screening_submission_claims
    where encounter_id = p_encounter_id and created_at <= now() - interval '5 minutes';
    insert into u_screen_private.screening_submission_claims (encounter_id)
    values (p_encounter_id) on conflict (encounter_id) do nothing returning claim_id into claim;
    if claim is null then return jsonb_build_object('status', 'pending'); end if;
    if progress->>'owner' is null then
        update public.encounters set guest_follow_up_email = p_guest_email
        where encounter_id = p_encounter_id and patient_user_id is null;
    end if;
    return jsonb_build_object('status', 'claimed', 'claim_id', claim);
end;
$$;

revoke all on function public.claim_screening_submission(uuid, text)
    from public, anon, authenticated, service_role;
grant execute on function public.claim_screening_submission(uuid, text) to service_role;

notify pgrst, 'reload schema';
commit;
