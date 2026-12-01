CREATE FUNCTION public.base2_lead_inbox_member(p_site text,p_user uuid)
RETURNS boolean LANGUAGE sql SECURITY INVOKER SET search_path=pg_catalog AS $$
 SELECT EXISTS (
   SELECT 1 FROM public.api_identity_memberships m JOIN public.api_identity_organizations o
     ON o.id=m.organization_id JOIN public.api_auth_users u ON u.id=m.user_id
   WHERE o.tenant_id=p_site AND m.user_id=p_user AND u.is_active
     AND m.status='active' AND m.role IN ('owner','admin')
   FOR SHARE OF m,u
 );
$$;

CREATE FUNCTION public.base2_lead_inbox_assignees(p_actor uuid,p_prefix text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE site text := current_setting('app.tenant_id',true);
BEGIN
 IF NOT public.base2_lead_inbox_member(site,p_actor) OR p_prefix IS NULL
      OR length(p_prefix)>80 THEN RETURN NULL; END IF;
 RETURN (SELECT coalesce(jsonb_agg(jsonb_build_object('id',q.user_id,'displayName',q.display_name)
                                  ORDER BY q.display_name,q.user_id),'[]'::jsonb)
 FROM (
   SELECT m.user_id,coalesce(nullif(left(btrim(u.display_name),120),''),'Unnamed member') display_name
   FROM public.api_identity_organizations o JOIN public.api_identity_memberships m ON m.organization_id=o.id
     JOIN public.api_auth_users u ON u.id=m.user_id
   WHERE o.tenant_id=site AND u.is_active AND m.status='active' AND m.role IN ('owner','admin')
     AND (p_prefix='' OR starts_with(lower(btrim(u.display_name)),lower(p_prefix)))
   ORDER BY 2,1 LIMIT 50
 ) q);
END;
$$;

CREATE FUNCTION public.base2_lead_inbox_find(
 p_actor uuid,p_submission uuid,p_status text,p_assignment text,p_assignee uuid,p_limit integer,p_before_at timestamptz,p_before_id uuid
)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE site text := current_setting('app.tenant_id',true); result jsonb;
BEGIN
 IF NOT public.base2_lead_inbox_member(site,p_actor) THEN RETURN NULL; END IF;
 IF p_limit IS NULL OR p_limit NOT BETWEEN 1 AND 50 OR ((p_before_at IS NULL) <> (p_before_id IS NULL))
    OR (p_status IS NOT NULL AND p_status NOT IN ('new','in_progress','handled'))
    OR p_assignment IS NULL OR p_assignment NOT IN ('any','unassigned','member')
    OR ((p_assignment='member') <> (p_assignee IS NOT NULL)) THEN RETURN NULL; END IF;
 IF p_submission IS NOT NULL THEN
   SELECT jsonb_build_object(
      'submissionId',s.id,'formKey',s.form_key,'receivedAt',s.created_at,'fields',s.payload,
      'status',coalesce(l.status,'new'),'revision',coalesce(l.revision,1),'assigneeId',l.assignee_id,
      'notes',coalesce((SELECT jsonb_agg(jsonb_build_object(
           'id',n.id,'body',n.body,'createdAt',n.created_at,'authorId',n.author_id) ORDER BY n.created_at,n.id)
           FROM public.sitecontent_leadinboxnote n WHERE n.state_id=s.id),'[]'::jsonb)
   ) INTO result
   FROM public.sitecontent_formsubmission s LEFT JOIN public.sitecontent_leadinboxstate l ON l.submission_id=s.id
   WHERE s.id=p_submission AND s.site_id=site AND s.retained_until>clock_timestamp()
     AND s.status NOT IN ('expired','rejected');
   RETURN result;
 END IF;
 SELECT coalesce(jsonb_agg(q.item ORDER BY q.created_at DESC,q.id DESC),'[]'::jsonb) INTO result
 FROM (
   SELECT s.created_at,s.id,jsonb_build_object(
     'submissionId',s.id,'formKey',s.form_key,'receivedAt',s.created_at,
     'status',coalesce(l.status,'new'),'revision',coalesce(l.revision,1),'assigneeId',l.assignee_id
   ) item
   FROM public.sitecontent_formsubmission s LEFT JOIN public.sitecontent_leadinboxstate l ON l.submission_id=s.id
   WHERE s.site_id=site AND s.retained_until>clock_timestamp() AND s.status NOT IN ('expired','rejected')
     AND (p_before_at IS NULL OR (s.created_at,s.id)<(p_before_at,p_before_id))
     AND (p_status IS NULL OR coalesce(l.status,'new')=p_status)
     AND (p_assignment='any' OR (p_assignment='unassigned' AND l.assignee_id IS NULL)
                           OR (p_assignment='member' AND l.assignee_id=p_assignee))
   ORDER BY s.created_at DESC,s.id DESC LIMIT p_limit+1
 ) q;
 RETURN result;
END;
$$;

CREATE FUNCTION public.base2_lead_inbox_patch(
 p_actor uuid,p_submission uuid,p_revision integer,p_status text,p_assignment text,p_assignee uuid,p_note text
)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE
 site text := current_setting('app.tenant_id',true);
 old_status text; old_revision integer; old_assignee uuid;
BEGIN
 IF NOT public.base2_lead_inbox_member(site,p_actor) THEN RETURN jsonb_build_object('error','not_found'); END IF;
 IF p_revision IS NULL OR p_revision NOT BETWEEN 1 AND 2147483646 OR p_assignment IS NULL
    OR p_assignment NOT IN ('keep','clear','set') OR ((p_assignment='set') <> (p_assignee IS NOT NULL))
    OR (p_status IS NOT NULL AND p_status NOT IN ('new','in_progress','handled'))
    OR (p_note IS NOT NULL AND (length(btrim(p_note))=0 OR length(p_note)>2000))
    OR (p_status IS NULL AND p_assignment='keep' AND p_note IS NULL) THEN
   RETURN jsonb_build_object('error','invalid_action');
 END IF;
 IF p_assignee IS NOT NULL AND NOT public.base2_lead_inbox_member(site,p_assignee) THEN
   RETURN jsonb_build_object('error','invalid_assignee');
 END IF;
 -- Serialize the inbox state and note write against the canonical parent's
 -- expiry/deletion and other edits, including the first write with no inbox row.
 PERFORM 1 FROM public.sitecontent_formsubmission s
 WHERE s.id=p_submission AND s.site_id=site AND s.retained_until>clock_timestamp()
   AND s.status NOT IN ('expired','rejected') FOR UPDATE;
 IF NOT FOUND THEN RETURN jsonb_build_object('error','not_found'); END IF;
 SELECT status,revision,assignee_id INTO old_status,old_revision,old_assignee
   FROM public.sitecontent_leadinboxstate WHERE submission_id=p_submission FOR UPDATE;
 old_status := coalesce(old_status,'new');
 old_revision := coalesce(old_revision,1);
 IF old_revision<>p_revision THEN RETURN jsonb_build_object('error','revision_conflict'); END IF;
 IF p_status IS NOT NULL AND p_status<>old_status AND NOT (
   (old_status='new' AND p_status='in_progress') OR
   (old_status='in_progress' AND p_status='handled') OR
   (old_status='handled' AND p_status='in_progress')
 ) THEN RETURN jsonb_build_object('error','invalid_transition'); END IF;
 IF p_note IS NOT NULL AND (
   SELECT count(*) FROM public.sitecontent_leadinboxnote WHERE state_id=p_submission
 ) >= 50 THEN RETURN jsonb_build_object('error','note_limit'); END IF;
 INSERT INTO public.sitecontent_leadinboxstate(submission_id,assignee_id,status,revision)
 VALUES(p_submission, CASE p_assignment WHEN 'keep' THEN old_assignee WHEN 'set' THEN p_assignee ELSE NULL END,
        coalesce(p_status,old_status),old_revision+1)
 ON CONFLICT(submission_id) DO UPDATE SET
   assignee_id=excluded.assignee_id,status=excluded.status,revision=excluded.revision;
 IF p_note IS NOT NULL THEN
   INSERT INTO public.sitecontent_leadinboxnote(state_id,author_id,body,created_at)
   VALUES(p_submission,p_actor,p_note,clock_timestamp());
 END IF;
 INSERT INTO public.sitecontent_workspaceauditevent(
   id,site_id,actor_ref,object_type,object_ref,action,outcome,correlation_id,metadata,created_at
 ) VALUES(gen_random_uuid(),site,p_actor::text,'lead_inbox','', 'lead.update','accepted',
          '','{}'::jsonb,clock_timestamp());
 RETURN jsonb_build_object('revision',old_revision+1);
END;
$$;

CREATE FUNCTION public.base2_lead_inbox_clear_notes()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
 IF TG_OP='DELETE' THEN
   DELETE FROM public.sitecontent_leadinboxnote WHERE state_id=OLD.id;
   DELETE FROM public.sitecontent_leadinboxstate WHERE submission_id=OLD.id;
   RETURN OLD;
 END IF;
 IF NEW.status IN ('expired','rejected') OR NEW.retained_until<=clock_timestamp()
    OR (OLD.payload <> '{}'::jsonb AND NEW.payload='{}'::jsonb) THEN
   DELETE FROM public.sitecontent_leadinboxnote WHERE state_id=OLD.id;
   DELETE FROM public.sitecontent_leadinboxstate WHERE submission_id=OLD.id;
 END IF;
 RETURN NEW;
END;
$$;
CREATE TRIGGER lead_inbox_clear_notes BEFORE DELETE OR UPDATE OF status,retained_until,payload
 ON public.sitecontent_formsubmission FOR EACH ROW EXECUTE FUNCTION public.base2_lead_inbox_clear_notes();

CREATE FUNCTION public.base2_lead_inbox_unassign()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
 IF TG_OP='DELETE' OR NEW.status<>'active' OR NEW.role NOT IN ('owner','admin') THEN
   UPDATE public.sitecontent_leadinboxstate l SET assignee_id=NULL,revision=l.revision+1
   FROM public.sitecontent_formsubmission s,public.api_identity_organizations o
   WHERE o.id=OLD.organization_id AND o.tenant_id=s.site_id AND l.submission_id=s.id
     AND l.assignee_id=OLD.user_id;
 END IF;
 IF TG_OP='DELETE' THEN RETURN OLD; END IF;
 RETURN NEW;
END;
$$;
CREATE TRIGGER lead_inbox_unassign BEFORE DELETE OR UPDATE OF status,role
 ON public.api_identity_memberships FOR EACH ROW EXECUTE FUNCTION public.base2_lead_inbox_unassign();

CREATE FUNCTION public.base2_lead_inbox_unassign_inactive()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
 IF OLD.is_active AND NOT NEW.is_active THEN
   UPDATE public.sitecontent_leadinboxstate SET assignee_id=NULL,revision=revision+1
   WHERE assignee_id=OLD.id;
 END IF;
 RETURN NEW;
END;
$$;
CREATE TRIGGER lead_inbox_unassign_inactive BEFORE UPDATE OF is_active
 ON public.api_auth_users FOR EACH ROW EXECUTE FUNCTION public.base2_lead_inbox_unassign_inactive();
