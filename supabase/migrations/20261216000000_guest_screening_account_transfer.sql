-- Transfer only an unfinished screening from the browser holding its original intake key.
begin;

create function public.claim_guest_screening(p_encounter_id uuid, p_guest_request_id uuid, p_patient_user_id uuid)
returns boolean language plpgsql security definer set search_path = '' as $$
declare
    current_owner uuid;
    progress jsonb;
begin
    if not exists (
        select 1 from auth.users u
        where u.id = p_patient_user_id and u.email_confirmed_at is not null
            and coalesce(u.raw_app_meta_data->>'role', 'patient') = 'patient'
    ) then
        return false;
    end if;

    select e.patient_user_id into current_owner
    from public.encounters e
    where e.encounter_id = p_encounter_id and e.guest_intake_request_id = p_guest_request_id
    for update;
    if not found then return false; end if;
    if current_owner is not null then return current_owner = p_patient_user_id; end if;

    progress := public.screening_progress(p_encounter_id);
    if progress is null or (progress->>'stopped')::boolean or (progress->>'submitted')::boolean
        or not exists (select 1 from public.encounters e
                       where e.encounter_id = p_encounter_id and e.visit_status = 'in_progress') then
        return false;
    end if;

    delete from u_screen_private.screening_submission_claims where encounter_id = p_encounter_id;
    update public.encounters set patient_user_id = p_patient_user_id, guest_follow_up_email = null
    where encounter_id = p_encounter_id;
    return true;
end;
$$;

create function public.save_owned_screening_step(p_encounter_id uuid, p_step text, p_data jsonb, p_expected_owner uuid)
returns boolean language plpgsql set search_path = '' as $$
begin
    perform 1 from public.encounters e
    where e.encounter_id = p_encounter_id and e.patient_user_id is not distinct from p_expected_owner
    for update;
    if not found then return false; end if;
    return public.save_screening_step(p_encounter_id, p_step, p_data);
end;
$$;

revoke all on function public.claim_guest_screening(uuid, uuid, uuid),
    public.save_owned_screening_step(uuid, text, jsonb, uuid) from public, anon, authenticated, service_role;
grant execute on function public.claim_guest_screening(uuid, uuid, uuid),
    public.save_owned_screening_step(uuid, text, jsonb, uuid) to service_role;

create or replace function public.claim_screening_submission(p_encounter_id uuid, p_guest_email text default null)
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

    if progress->>'owner' is null then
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

create or replace function public.finish_screening_submission(p_encounter_id uuid, p_claim_id uuid, p_note jsonb)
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
    if progress is null or progress->>'owner' is null or (progress->>'stopped')::boolean then return false; end if;
    if (progress->>'submitted')::boolean then return true; end if;
    insert into public.soap_notes (encounter_id, chief_complaint, hpi, relevant_history, objective,
        assessment, plan, review_status)
    select p_encounter_id, n.chief_complaint, n.hpi, n.relevant_history, n.objective, n.assessment, n.plan, 'pending'
    from jsonb_to_record(p_note) as n(chief_complaint text, hpi text, relevant_history text, objective text,
        assessment text, plan text);
    return true;
end;
$$;

notify pgrst, 'reload schema';
commit;
