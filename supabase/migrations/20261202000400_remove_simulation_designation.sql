-- Remove fictional designation as a prerequisite while retaining the recorded safety-
-- outcome gate.

begin;

create or replace function u_screen_private.check_visit_decision(p_encounter_id uuid, p_decision text)
returns void language plpgsql stable set search_path = '' as $$
declare
    safety text := u_screen_private.visit_safety(p_encounter_id);
begin
    if not coalesce((
        (safety = 'CONTINUE' and p_decision in ('no_prescription', 'simulated_prescription'))
        or (safety in ('URGENT', 'EMERGENCY', 'ESCALATION_REQUIRED') and p_decision = 'escalation')
    ), false) then
        raise exception 'This decision is unavailable for the recorded safety outcome' using errcode = '22023';
    end if;
end;
$$;

-- Keep any past designations and audit events for historical review.
drop function public.mark_fictional_visit(uuid, boolean);

notify pgrst, 'reload schema';
commit;
