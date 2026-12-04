CREATE TABLE quota_policy (
  singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
  revision bigint NOT NULL CHECK (revision > 0),
  policy jsonb NOT NULL CHECK (jsonb_typeof(policy) = 'object'),
  changed_at timestamptz NOT NULL DEFAULT now()
);

INSERT INTO quota_policy (singleton, revision, policy) VALUES (true, 1,
  '{"enabled":false,"observationMaxAgeSecs":3600,"reserveBps":1500,"burstAllowanceTokens":0,"accounts":{},"routes":[],"classes":{}}');

CREATE TABLE quota_policy_audit (
  revision bigint PRIMARY KEY,
  changed_at timestamptz NOT NULL DEFAULT now(),
  actor text NOT NULL CHECK (octet_length(actor) BETWEEN 1 AND 128),
  reason text NOT NULL CHECK (octet_length(reason) BETWEEN 1 AND 512),
  old_policy jsonb NOT NULL,
  new_policy jsonb NOT NULL
);

CREATE TABLE quota_account_locks (
  account_key text PRIMARY KEY CHECK (octet_length(account_key) BETWEEN 1 AND 128),
  paused_at timestamptz,
  pause_reason text CHECK (pause_reason IS NULL OR octet_length(pause_reason) <= 128),
  paused_revision bigint
);

CREATE TABLE quota_reservations (
  attempt_id text NOT NULL REFERENCES attempts (id),
  epoch bigint NOT NULL CHECK (epoch > 0),
  task_id text NOT NULL REFERENCES tasks (id),
  account_key text NOT NULL REFERENCES quota_account_locks (account_key),
  class_key text NOT NULL CHECK (octet_length(class_key) BETWEEN 1 AND 128),
  risk text NOT NULL CHECK (risk IN ('low', 'high')),
  round integer NOT NULL CHECK (round > 0),
  reserved_tokens bigint NOT NULL CHECK (reserved_tokens > 0),
  charged_tokens bigint NOT NULL DEFAULT 0 CHECK (charged_tokens >= 0),
  active boolean NOT NULL DEFAULT true,
  window_from timestamptz NOT NULL,
  reset_at timestamptz NOT NULL CHECK (reset_at > window_from),
  reported_usage jsonb,
  charged_basis text NOT NULL DEFAULT 'reserved_estimate'
    CHECK (charged_basis IN ('reserved_estimate', 'reported_token_proxy')),
  created_at timestamptz NOT NULL DEFAULT now(),
  settled_at timestamptz,
  PRIMARY KEY (attempt_id, epoch)
);
CREATE INDEX quota_reservations_window ON quota_reservations (account_key, window_from, reset_at);
CREATE INDEX quota_reservations_task ON quota_reservations (task_id, round);

CREATE TABLE quota_decisions (
  attempt_id text NOT NULL REFERENCES attempts (id),
  epoch bigint NOT NULL CHECK (epoch > 0),
  revision bigint NOT NULL,
  reason text NOT NULL CHECK (octet_length(reason) BETWEEN 1 AND 64),
  decided_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (attempt_id, epoch, revision)
);

CREATE FUNCTION quota_lock_policy() RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
BEGIN
  PERFORM 1 FROM public.quota_policy WHERE singleton FOR SHARE;
END $$;

CREATE FUNCTION quota_lock_account(p_account text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
BEGIN
  INSERT INTO public.quota_account_locks (account_key) VALUES (p_account) ON CONFLICT DO NOTHING;
  PERFORM 1 FROM public.quota_account_locks WHERE account_key = p_account FOR UPDATE;
END $$;

CREATE FUNCTION quota_pause_account(p_account text, p_reason text) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
BEGIN
  UPDATE public.quota_account_locks
     SET paused_at = coalesce(paused_at, now()),
         pause_reason = coalesce(pause_reason, left(p_reason, 128)),
         paused_revision = coalesce(paused_revision, (SELECT revision FROM public.quota_policy WHERE singleton))
   WHERE account_key = p_account;
END $$;

CREATE FUNCTION quota_account_state(p_account text) RETURNS TABLE (paused boolean, pause_reason text)
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
  SELECT paused_at IS NOT NULL, quota_account_locks.pause_reason
    FROM public.quota_account_locks WHERE account_key = p_account
$$;

CREATE FUNCTION quota_settle(p_attempt text, p_epoch bigint, p_usage jsonb) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
DECLARE
  account text;
  attempt_status text;
  attempt_epoch bigint;
  reserved bigint;
  reported_proxy numeric;
  source text;
  units text;
BEGIN
  SELECT status, lease_epoch INTO attempt_status, attempt_epoch
    FROM public.attempts WHERE id = p_attempt;
  -- The caller transitions the attempt before settling, in the same transaction.
  -- Never allow a direct helper call to release an in-flight reservation.
  IF attempt_status IN ('leased', 'running', 'checkpointing') AND attempt_epoch = p_epoch THEN
    RETURN NULL;
  END IF;
  SELECT account_key, reserved_tokens INTO account, reserved
    FROM public.quota_reservations WHERE attempt_id = p_attempt AND epoch = p_epoch FOR UPDATE;
  IF account IS NULL THEN RETURN NULL; END IF;
  PERFORM public.quota_lock_account(account);
  SELECT policy->'accounts'->account->'budget'->>'source',
         policy->'accounts'->account->'budget'->>'units'
    INTO source, units FROM public.quota_policy WHERE singleton;
  IF p_usage IS NOT NULL AND source = 'operatorBudget' AND units = 'tokenProxy'
     AND jsonb_typeof(p_usage->'input_tokens') = 'number'
     AND jsonb_typeof(p_usage->'output_tokens') = 'number'
     AND jsonb_typeof(p_usage->'cache_read_tokens') = 'number'
     AND jsonb_typeof(p_usage->'cache_creation_tokens') = 'number'
     AND (p_usage->>'input_tokens')::numeric >= 0
     AND (p_usage->>'output_tokens')::numeric >= 0
     AND (p_usage->>'cache_read_tokens')::numeric >= 0
     AND (p_usage->>'cache_creation_tokens')::numeric >= 0 THEN
    reported_proxy := (p_usage->>'input_tokens')::numeric + (p_usage->>'output_tokens')::numeric
                    + (p_usage->>'cache_read_tokens')::numeric + (p_usage->>'cache_creation_tokens')::numeric;
  END IF;
  UPDATE public.quota_reservations SET active = false,
      charged_tokens = GREATEST(charged_tokens, reserved_tokens,
        CASE WHEN reported_proxy IS NULL THEN 0 ELSE LEAST(reported_proxy, 9223372036854775807)::bigint END),
      charged_basis = CASE WHEN reported_proxy IS NOT NULL THEN 'reported_token_proxy' ELSE charged_basis END,
      reported_usage = coalesce(p_usage, reported_usage), settled_at = coalesce(settled_at, now())
    WHERE attempt_id = p_attempt AND epoch = p_epoch;
  IF p_usage IS NOT NULL AND (source <> 'operatorBudget' OR units <> 'tokenProxy' OR reported_proxy IS NULL
     OR reported_proxy > 9223372036854775807) THEN
    PERFORM public.quota_pause_account(account,
      CASE WHEN reported_proxy > 9223372036854775807 THEN 'usage_overflow' ELSE 'conversion_unknown' END);
  END IF;
  RETURN account;
END $$;

CREATE FUNCTION quota_add_reservation(
  p_attempt text, p_epoch bigint, p_task text, p_account text, p_class text,
  p_risk text, p_round integer, p_reserved bigint, p_window timestamptz, p_reset timestamptz
) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
DECLARE
  policy_doc jsonb;
  account_doc jsonb;
  budget_doc jsonb;
  limits_doc jsonb;
  allowance numeric;
  reserve_bps numeric;
  safe_limit numeric;
  paced_limit numeric;
  burst numeric;
  max_age numeric;
  reset_period numeric;
  duration numeric;
  elapsed numeric;
  observed_at timestamptz;
  window_start timestamptz;
  window_reset timestamptz;
  now_at timestamptz;
  class_limit numeric;
  task_limit numeric;
  turn_limit numeric;
  round_limit numeric;
  class_max_turns numeric;
  class_max_rounds numeric;
  account_consumed numeric;
  account_reserved numeric;
  class_consumed numeric;
  class_reserved numeric;
  task_consumed numeric;
  task_reserved numeric;
  turn_consumed numeric;
  turn_reserved numeric;
  round_consumed numeric;
  round_reserved numeric;
  in_flight bigint;
  class_in_flight bigint;
  concurrency_limit numeric;
  class_concurrency_limit numeric;
  max_u64 CONSTANT numeric := 18446744073709551615;
  max_i64 CONSTANT numeric := 9223372036854775807;
  max_u32 CONSTANT numeric := 4294967295;
BEGIN
  PERFORM public.quota_lock_policy();
  SELECT policy INTO policy_doc FROM public.quota_policy WHERE singleton;
  IF jsonb_typeof(policy_doc->'enabled') IS DISTINCT FROM 'boolean'
     OR policy_doc->>'enabled' IS DISTINCT FROM 'true'
     OR jsonb_typeof(policy_doc->'observationMaxAgeSecs') IS DISTINCT FROM 'number'
     OR jsonb_typeof(policy_doc->'reserveBps') IS DISTINCT FROM 'number'
     OR jsonb_typeof(policy_doc->'burstAllowanceTokens') IS DISTINCT FROM 'number' THEN
    RAISE EXCEPTION 'quota policy is disabled or has invalid required metadata' USING ERRCODE = 'XP429';
  END IF;
  max_age := (policy_doc->>'observationMaxAgeSecs')::numeric;
  reserve_bps := (policy_doc->>'reserveBps')::numeric;
  burst := (policy_doc->>'burstAllowanceTokens')::numeric;
  IF max_age < 1 OR trunc(max_age) <> max_age OR max_age > max_u64
     OR reserve_bps < 0 OR trunc(reserve_bps) <> reserve_bps OR reserve_bps > 10000
     OR burst < 0 OR trunc(burst) <> burst OR burst > max_u64 THEN
    RAISE EXCEPTION 'quota policy numeric metadata is invalid' USING ERRCODE = 'XP429';
  END IF;

  account_doc := policy_doc->'accounts'->p_account;
  PERFORM public.quota_lock_account(p_account);
  IF EXISTS (SELECT 1 FROM public.quota_account_locks
              WHERE account_key = p_account AND paused_at IS NOT NULL) THEN
    RAISE EXCEPTION 'quota account is paused' USING ERRCODE = 'XP429';
  END IF;
  budget_doc := account_doc->'budget';
  IF jsonb_typeof(account_doc) IS DISTINCT FROM 'object'
     OR jsonb_typeof(account_doc->'provider') IS DISTINCT FROM 'string'
     OR jsonb_typeof(account_doc->'maxConcurrency') IS DISTINCT FROM 'number'
     OR jsonb_typeof(budget_doc) IS DISTINCT FROM 'object'
     OR jsonb_typeof(budget_doc->'allowance') IS DISTINCT FROM 'number'
     OR jsonb_typeof(budget_doc->'source') IS DISTINCT FROM 'string'
     OR jsonb_typeof(budget_doc->'units') IS DISTINCT FROM 'string'
     OR jsonb_typeof(budget_doc->'provenance') IS DISTINCT FROM 'string'
     OR jsonb_typeof(budget_doc->'resetPeriodSecs') IS DISTINCT FROM 'number'
     OR jsonb_typeof(budget_doc->'resetTimezone') IS DISTINCT FROM 'string'
     OR jsonb_typeof(budget_doc->'exhausted') IS DISTINCT FROM 'boolean'
     OR jsonb_typeof(budget_doc->'resetConfirmed') IS DISTINCT FROM 'boolean'
     OR jsonb_typeof(budget_doc->'validFrom') IS DISTINCT FROM 'string'
     OR jsonb_typeof(budget_doc->'resetAt') IS DISTINCT FROM 'string'
     OR jsonb_typeof(budget_doc->'observedAt') IS DISTINCT FROM 'string'
     OR NOT ((budget_doc->>'source' = 'supportedAllowance' AND budget_doc->>'units' = 'providerTokens')
          OR (budget_doc->>'source' = 'operatorBudget' AND budget_doc->>'units' = 'tokenProxy')) THEN
    RAISE EXCEPTION 'quota account or required budget metadata is unknown or invalid' USING ERRCODE = 'XP429';
  END IF;
  allowance := (budget_doc->>'allowance')::numeric;
  reset_period := (budget_doc->>'resetPeriodSecs')::numeric;
  concurrency_limit := (account_doc->>'maxConcurrency')::numeric;
  IF allowance < 0 OR trunc(allowance) <> allowance OR allowance > max_u64
     OR reset_period < 1 OR trunc(reset_period) <> reset_period OR reset_period > max_u64
     OR btrim(account_doc->>'provider') = '' OR octet_length(account_doc->>'provider') > 128
     OR btrim(budget_doc->>'provenance') = '' OR octet_length(budget_doc->>'provenance') > 256
     OR btrim(budget_doc->>'resetTimezone') = '' OR octet_length(budget_doc->>'resetTimezone') > 128
     OR concurrency_limit < 1 OR trunc(concurrency_limit) <> concurrency_limit OR concurrency_limit > max_u32 THEN
    RAISE EXCEPTION 'quota account limits or allowance are invalid' USING ERRCODE = 'XP429';
  END IF;
  IF budget_doc ? 'usagePercent' AND jsonb_typeof(budget_doc->'usagePercent') NOT IN ('null', 'number') THEN
    RAISE EXCEPTION 'quota account usage percentage is invalid' USING ERRCODE = 'XP429';
  END IF;
  IF jsonb_typeof(budget_doc->'usagePercent') = 'number'
     AND ((budget_doc->>'usagePercent')::numeric < 0 OR (budget_doc->>'usagePercent')::numeric > 99
       OR trunc((budget_doc->>'usagePercent')::numeric) <> (budget_doc->>'usagePercent')::numeric) THEN
    RAISE EXCEPTION 'quota account usage percentage is exhausted or invalid' USING ERRCODE = 'XP429';
  END IF;
  IF budget_doc->'exhausted' IS DISTINCT FROM 'false'::jsonb
     OR budget_doc->'resetConfirmed' IS DISTINCT FROM 'true'::jsonb THEN
    RAISE EXCEPTION 'quota account is exhausted or awaiting reset confirmation' USING ERRCODE = 'XP429';
  END IF;
  BEGIN
    window_start := (budget_doc->>'validFrom')::timestamptz;
    window_reset := (budget_doc->>'resetAt')::timestamptz;
    observed_at := (budget_doc->>'observedAt')::timestamptz;
  EXCEPTION WHEN others THEN
    RAISE EXCEPTION 'quota account timestamps are invalid' USING ERRCODE = 'XP429';
  END;
  now_at := clock_timestamp();
  IF window_start IS DISTINCT FROM p_window OR window_reset IS DISTINCT FROM p_reset OR window_reset <= window_start
     OR extract(epoch FROM (window_reset - window_start)) > reset_period
     OR window_start > now_at OR now_at >= window_reset OR observed_at < window_start OR observed_at > now_at
     OR extract(epoch FROM (now_at - observed_at)) > max_age THEN
    RAISE EXCEPTION 'quota account budget window is stale, future, or mismatched' USING ERRCODE = 'XP429';
  END IF;
  duration := extract(epoch FROM (window_reset - window_start));
  elapsed := extract(epoch FROM (now_at - window_start));
  IF duration <= 0 OR elapsed < 0 OR elapsed >= duration THEN
    RAISE EXCEPTION 'quota account budget window is invalid' USING ERRCODE = 'XP429';
  END IF;
  IF p_epoch IS NULL OR p_reserved IS NULL OR p_round IS NULL OR p_risk IS NULL
     OR p_window IS NULL OR p_reset IS NULL OR p_epoch <= 0 OR p_reserved <= 0 OR p_round <= 0
     OR p_risk NOT IN ('low', 'high') THEN
    RAISE EXCEPTION 'quota reservation request metadata is invalid' USING ERRCODE = 'XP429';
  END IF;

  limits_doc := policy_doc->'classes'->p_class->(CASE WHEN p_risk = 'high' THEN 'highRisk' ELSE 'lowRisk' END);
  IF jsonb_typeof(limits_doc) IS DISTINCT FROM 'object'
     OR jsonb_typeof(limits_doc->'maxTokensPerClass') IS DISTINCT FROM 'number'
     OR jsonb_typeof(limits_doc->'maxTokensPerTask') IS DISTINCT FROM 'number'
     OR jsonb_typeof(limits_doc->'maxTokensPerTurn') IS DISTINCT FROM 'number'
     OR jsonb_typeof(limits_doc->'maxTokensPerRound') IS DISTINCT FROM 'number'
     OR jsonb_typeof(limits_doc->'maxConcurrency') IS DISTINCT FROM 'number'
     OR jsonb_typeof(limits_doc->'maxTurns') IS DISTINCT FROM 'number'
     OR jsonb_typeof(limits_doc->'maxRounds') IS DISTINCT FROM 'number' THEN
    RAISE EXCEPTION 'quota class limits are unknown or invalid' USING ERRCODE = 'XP429';
  END IF;
  class_limit := (limits_doc->>'maxTokensPerClass')::numeric;
  task_limit := (limits_doc->>'maxTokensPerTask')::numeric;
  turn_limit := (limits_doc->>'maxTokensPerTurn')::numeric;
  round_limit := (limits_doc->>'maxTokensPerRound')::numeric;
  class_concurrency_limit := (limits_doc->>'maxConcurrency')::numeric;
  class_max_turns := (limits_doc->>'maxTurns')::numeric;
  class_max_rounds := (limits_doc->>'maxRounds')::numeric;
  IF class_limit < 1 OR trunc(class_limit) <> class_limit OR class_limit > max_u64
     OR task_limit < 1 OR trunc(task_limit) <> task_limit OR task_limit > max_u64
     OR turn_limit < 1 OR trunc(turn_limit) <> turn_limit OR turn_limit > max_u64
     OR round_limit < 1 OR trunc(round_limit) <> round_limit OR round_limit > max_u64
     OR class_concurrency_limit < 1 OR trunc(class_concurrency_limit) <> class_concurrency_limit OR class_concurrency_limit > max_u32
     OR class_max_turns < 1 OR trunc(class_max_turns) <> class_max_turns OR class_max_turns > max_u32
     OR class_max_rounds < 1 OR trunc(class_max_rounds) <> class_max_rounds OR class_max_rounds > max_u32 THEN
    RAISE EXCEPTION 'quota class limits are invalid' USING ERRCODE = 'XP429';
  END IF;
  IF p_epoch::numeric > class_max_turns OR p_round::numeric > class_max_rounds THEN
    RAISE EXCEPTION 'quota turn or round limit is exhausted' USING ERRCODE = 'XP429';
  END IF;

  IF NOT EXISTS (
    SELECT 1 FROM jsonb_array_elements(policy_doc->'routes') AS routes(route_doc)
    WHERE route_doc->>'account' = p_account AND route_doc->>'qualified' = 'true'
      AND route_doc->>'agent' = (SELECT t.spec->'command'->>'agent' FROM public.tasks t JOIN public.attempts a ON a.task_id = t.id WHERE a.id = p_attempt)
      AND route_doc->>'model' = (SELECT t.spec->'command'->'argv'->>1 FROM public.tasks t JOIN public.attempts a ON a.task_id = t.id WHERE a.id = p_attempt)
      AND (p_risk = 'low' OR coalesce(route_doc->>'maxRisk', 'low') = 'high')
  ) THEN
    RAISE EXCEPTION 'quota route is not qualified for this task' USING ERRCODE = 'XP429';
  END IF;
  IF NOT EXISTS (
    SELECT 1 FROM public.attempts a JOIN public.tasks t ON t.id = a.task_id
    WHERE a.id = p_attempt AND a.task_id = p_task AND a.status = 'queued' AND a.lease_epoch + 1 = p_epoch
      AND t.spec->'quota'->>'account' = p_account AND t.spec->'quota'->>'class' = p_class
      AND jsonb_typeof(t.spec->'quota'->'estimatedTokens') = 'number'
      AND (t.spec->'quota'->>'estimatedTokens')::numeric = p_reserved::numeric
      AND coalesce(t.spec->'quota'->>'risk', 'high') = p_risk
      AND coalesce((t.spec->'quota'->>'round')::numeric, 1) = p_round
  ) THEN
    RAISE EXCEPTION 'quota reservation does not match a queued task' USING ERRCODE = 'XP429';
  END IF;

  safe_limit := floor(allowance * (10000 - reserve_bps) / 10000);
  paced_limit := least(safe_limit, floor(safe_limit * elapsed / duration) + burst);
  SELECT coalesce(sum(r.charged_tokens::numeric) FILTER (WHERE r.window_from = p_window AND r.reset_at = p_reset), 0),
         coalesce(sum(r.reserved_tokens::numeric) FILTER (WHERE r.active AND r.window_from = p_window AND r.reset_at = p_reset), 0),
         coalesce(sum(r.charged_tokens::numeric) FILTER (WHERE r.class_key = p_class AND r.window_from = p_window AND r.reset_at = p_reset), 0),
         coalesce(sum(r.reserved_tokens::numeric) FILTER (WHERE r.class_key = p_class AND r.active AND r.window_from = p_window AND r.reset_at = p_reset), 0),
         coalesce(sum(r.charged_tokens::numeric) FILTER (WHERE r.task_id = p_task), 0),
         coalesce(sum(r.reserved_tokens::numeric) FILTER (WHERE r.task_id = p_task AND r.active), 0),
         coalesce(sum(r.charged_tokens::numeric) FILTER (WHERE r.attempt_id = p_attempt AND r.epoch = p_epoch), 0),
         coalesce(sum(r.reserved_tokens::numeric) FILTER (WHERE r.attempt_id = p_attempt AND r.epoch = p_epoch AND r.active), 0),
         coalesce(sum(r.charged_tokens::numeric) FILTER (WHERE r.task_id = p_task AND r.round = p_round), 0),
         coalesce(sum(r.reserved_tokens::numeric) FILTER (WHERE r.task_id = p_task AND r.round = p_round AND r.active), 0),
         count(*) FILTER (WHERE r.active),
         count(*) FILTER (WHERE r.active AND r.class_key = p_class)
    INTO account_consumed, account_reserved, class_consumed, class_reserved,
         task_consumed, task_reserved, turn_consumed, turn_reserved, round_consumed, round_reserved,
         in_flight, class_in_flight
    FROM public.quota_reservations r
    WHERE r.account_key = p_account;
  IF greatest(account_consumed, account_reserved, class_consumed, class_reserved,
              task_consumed, task_reserved, turn_consumed, turn_reserved, round_consumed, round_reserved) > max_i64
     OR account_consumed + account_reserved + p_reserved::numeric > max_i64
     OR class_consumed + class_reserved + p_reserved::numeric > max_i64
     OR task_consumed + task_reserved + p_reserved::numeric > max_i64
     OR turn_consumed + turn_reserved + p_reserved::numeric > max_i64
     OR round_consumed + round_reserved + p_reserved::numeric > max_i64 THEN
    RAISE EXCEPTION 'quota usage sum overflows supported range' USING ERRCODE = 'XP429';
  END IF;
  IF account_consumed + account_reserved + p_reserved::numeric > safe_limit
     OR account_consumed + account_reserved + p_reserved::numeric > paced_limit
     OR class_consumed + class_reserved + p_reserved::numeric > class_limit
     OR task_consumed + task_reserved + p_reserved::numeric > task_limit
     OR turn_consumed + turn_reserved + p_reserved::numeric > turn_limit
     OR round_consumed + round_reserved + p_reserved::numeric > round_limit
     OR in_flight >= concurrency_limit OR class_in_flight >= class_concurrency_limit THEN
    RAISE EXCEPTION 'quota budget, token limit, pacing, or concurrency is exhausted' USING ERRCODE = 'XP429';
  END IF;

  INSERT INTO public.quota_reservations
    (attempt_id, epoch, task_id, account_key, class_key, risk, round, reserved_tokens, window_from, reset_at)
    VALUES (p_attempt, p_epoch, p_task, p_account, p_class, p_risk, p_round, p_reserved, p_window, p_reset);
END $$;

CREATE FUNCTION quota_install_policy(p_actor text, p_reason text, p_policy jsonb) RETURNS bigint
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
DECLARE
  old_revision bigint;
  next_revision bigint;
  old_policy jsonb;
BEGIN
  IF p_actor IS DISTINCT FROM session_user OR octet_length(p_reason) NOT BETWEEN 1 AND 512
     OR jsonb_typeof(p_policy) <> 'object' OR jsonb_typeof(p_policy->'enabled') <> 'boolean' THEN
    RAISE EXCEPTION 'invalid quota policy import metadata' USING ERRCODE = '22023';
  END IF;
  SELECT revision, policy INTO old_revision, old_policy
    FROM public.quota_policy WHERE singleton FOR UPDATE;
  IF old_policy = p_policy THEN RETURN old_revision; END IF;
  IF p_policy->>'enabled' = 'true' AND EXISTS (
    SELECT 1 FROM public.attempts a
    LEFT JOIN public.quota_reservations r ON r.attempt_id = a.id AND r.epoch = a.lease_epoch AND r.active
    WHERE a.status IN ('leased', 'running', 'checkpointing') AND r.attempt_id IS NULL
  ) THEN
    RAISE EXCEPTION 'live attempts without quota reservations prevent enabling or resetting quota policy'
      USING ERRCODE = 'XP429';
  END IF;
  next_revision := old_revision + 1;
  UPDATE public.quota_policy SET revision = next_revision, policy = p_policy, changed_at = now() WHERE singleton;
  INSERT INTO public.quota_policy_audit (revision, actor, reason, old_policy, new_policy)
    VALUES (next_revision, session_user, p_reason, old_policy, p_policy);
  INSERT INTO public.quota_account_locks (account_key)
    SELECT jsonb_object_keys(p_policy->'accounts') ON CONFLICT DO NOTHING;
  UPDATE public.quota_account_locks l SET paused_at = NULL, pause_reason = NULL, paused_revision = NULL
    FROM jsonb_each(p_policy->'accounts') a(account_key, account_value)
    WHERE l.account_key = a.account_key AND l.paused_at IS NOT NULL
      AND a.account_value->'budget'->>'resetConfirmed' = 'true'
      AND a.account_value->'budget'->>'exhausted' = 'false'
      AND (a.account_value->'budget'->>'allowance') IS NOT NULL
      AND (a.account_value->'budget'->>'allowance')::numeric > 0
      AND (
        (a.account_value->'budget'->>'source' = 'operatorBudget'
          AND a.account_value->'budget'->>'units' = 'tokenProxy'
          AND (a.account_value->'budget'->>'usagePercent' IS NULL
            OR (jsonb_typeof(a.account_value->'budget'->'usagePercent') = 'number'
              AND (a.account_value->'budget'->>'usagePercent')::integer < 100)))
        OR
        (a.account_value->'budget'->>'source' = 'supportedAllowance'
          AND a.account_value->'budget'->>'units' = 'providerTokens'
          AND jsonb_typeof(a.account_value->'budget'->'usagePercent') = 'number'
          AND (a.account_value->'budget'->>'usagePercent')::integer < 100)
      )
      AND (a.account_value->'budget'->>'observedAt')::timestamptz > l.paused_at;
  RETURN next_revision;
END $$;

CREATE FUNCTION quota_require_reservation() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
DECLARE
  enabled boolean;
BEGIN
  IF NEW.status = 'leased' AND OLD.status = 'queued' THEN
    SELECT (policy->>'enabled')::boolean INTO enabled FROM public.quota_policy WHERE singleton FOR SHARE;
    IF enabled AND NOT EXISTS (
      SELECT 1 FROM public.quota_reservations r
      WHERE r.attempt_id = NEW.id AND r.epoch = NEW.lease_epoch AND r.active
    ) THEN
      RAISE EXCEPTION 'attempt % cannot be leased without an active quota reservation', NEW.id USING ERRCODE = 'XP429';
    END IF;
  END IF;
  RETURN NEW;
END $$;

CREATE FUNCTION quota_snapshot() RETURNS jsonb
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
  SELECT jsonb_build_object(
    'revision', p.revision,
    'policy', p.policy,
    'changedAt', p.changed_at,
    'accounts', coalesce((
      SELECT jsonb_agg(jsonb_build_object(
        'account', l.account_key,
        'pausedAt', l.paused_at,
        'pauseReason', l.pause_reason,
        'reservedTokens', coalesce(r.reserved, 0),
        'chargedTokens', coalesce(r.charged, 0)
      ) ORDER BY l.account_key)
      FROM public.quota_account_locks l
      LEFT JOIN LATERAL (
        SELECT sum(reserved_tokens) FILTER (WHERE active) AS reserved,
               sum(charged_tokens) AS charged
          FROM public.quota_reservations WHERE account_key = l.account_key
      ) r ON true
    ), '[]'::jsonb),
    'parkDecisions', coalesce((
      SELECT jsonb_object_agg(reason, count)
        FROM (SELECT reason, count(*) FROM public.quota_decisions
               WHERE revision = p.revision GROUP BY reason) d
    ), '{}'::jsonb)
  )
  FROM public.quota_policy p WHERE p.singleton
$$;
CREATE TRIGGER quota_require_reservation BEFORE UPDATE ON attempts
  FOR EACH ROW EXECUTE FUNCTION quota_require_reservation();

REVOKE ALL ON quota_policy, quota_policy_audit, quota_account_locks, quota_decisions FROM PUBLIC, exec_pool_runner;
REVOKE ALL ON quota_reservations FROM PUBLIC, exec_pool_runner;
GRANT SELECT ON quota_policy, quota_reservations TO exec_pool_runner;
GRANT INSERT ON quota_decisions TO exec_pool_runner;
GRANT SELECT (attempt_id, epoch, revision) ON quota_decisions TO exec_pool_runner;
REVOKE ALL ON FUNCTION quota_lock_policy(), quota_lock_account(text), quota_pause_account(text, text),
  quota_account_state(text), quota_settle(text, bigint, jsonb),
  quota_add_reservation(text, bigint, text, text, text, text, integer, bigint, timestamptz, timestamptz),
  quota_install_policy(text, text, jsonb), quota_require_reservation(), quota_snapshot() FROM PUBLIC, exec_pool_runner;
GRANT EXECUTE ON FUNCTION quota_lock_policy(), quota_lock_account(text), quota_pause_account(text, text),
  quota_account_state(text), quota_settle(text, bigint, jsonb),
  quota_add_reservation(text, bigint, text, text, text, text, integer, bigint, timestamptz, timestamptz)
  TO exec_pool_runner;
GRANT EXECUTE ON FUNCTION quota_snapshot() TO exec_pool_runner, exec_pool_submit;

CREATE OR REPLACE FUNCTION submit_task_shaped(p_spec jsonb, OUT o_task text, OUT o_attempt text,
  OUT o_duplicate boolean)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  cmd jsonb := p_spec->'command';
  src jsonb := p_spec->'source';
  argv jsonb := cmd->'argv';
  caps jsonb := p_spec->'capabilities';
  known jsonb;
  quota jsonb := p_spec->'quota';
BEGIN
  IF jsonb_typeof(p_spec) IS DISTINCT FROM 'object' OR jsonb_typeof(cmd) IS DISTINCT FROM 'object'
     OR jsonb_typeof(src) IS DISTINCT FROM 'object' OR jsonb_typeof(argv) IS DISTINCT FROM 'array'
     OR jsonb_typeof(caps) IS DISTINCT FROM 'array' THEN
    RAISE EXCEPTION 'submit_task: not a task' USING ERRCODE = '22023';
  END IF;
  IF (
    (SELECT array_agg(k) FROM jsonb_object_keys(p_spec) k) <@ ARRAY['schema_version', 'idempotency_key', 'source',
      'command', 'capabilities', 'resource_class', 'credential_class', 'retry', 'pins', 'quota']
    AND (SELECT array_agg(k) FROM jsonb_object_keys(p_spec) k) @> ARRAY['schema_version', 'idempotency_key',
      'source', 'command', 'capabilities', 'resource_class', 'credential_class', 'retry', 'pins']
    AND (SELECT array_agg(k) FROM jsonb_object_keys(src) k) <@ ARRAY['repo', 'rev']
    AND (SELECT array_agg(k) FROM jsonb_object_keys(src) k) @> ARRAY['repo', 'rev']
    AND (SELECT array_agg(k) FROM jsonb_object_keys(cmd) k) <@ ARRAY['agent', 'argv', 'workdir']
    AND (SELECT array_agg(k) FROM jsonb_object_keys(cmd) k) @> ARRAY['agent', 'argv', 'workdir']
    AND p_spec->'schema_version' = '1' AND p_spec->'pins' = '{}'
    AND jsonb_array_length(caps) <= 8
    AND NOT EXISTS (SELECT FROM jsonb_array_elements(caps) c
      WHERE jsonb_typeof(c) <> 'string' OR c #>> '{}' !~ '^[a-z][a-z0-9-]{0,31}$')
    AND caps = coalesce((SELECT jsonb_agg(DISTINCT c COLLATE "C" ORDER BY c COLLATE "C")
      FROM jsonb_array_elements_text(caps) c), '[]')
    AND p_spec->'retry' = '{"max_attempts": 1}' AND p_spec->'resource_class' = '"small"'
    AND p_spec->'credential_class' = '"slot"'
    AND jsonb_typeof(p_spec->'idempotency_key') = 'string' AND p_spec->>'idempotency_key' <> ''
    AND jsonb_typeof(src->'repo') = 'string' AND src->>'repo' LIKE 'https://_%'
    AND jsonb_typeof(src->'rev') = 'string' AND src->>'rev' <> '' AND src->>'rev' NOT LIKE '-%'
    AND cmd->'agent' IN ('"claude"', '"codex"', '"pi"')
    AND jsonb_typeof(cmd->'workdir') = 'string' AND cmd->>'workdir' <> '' AND cmd->>'workdir' NOT LIKE '/%'
    AND cmd->>'workdir' !~ '(^|/)\.\.(/|$)'
    AND jsonb_array_length(argv) IN (1, 2)
    AND NOT EXISTS (SELECT FROM jsonb_array_elements(argv) a WHERE jsonb_typeof(a) <> 'string')
    AND argv->>0 <> '' AND (jsonb_array_length(argv) = 1 OR (argv->>1 <> '' AND argv->>1 NOT LIKE '-%'))
  ) IS NOT TRUE THEN
    RAISE EXCEPTION 'submit_task: not a task exec-pool submit makes' USING ERRCODE = '22023';
  END IF;
  IF p_spec ? 'quota' THEN
    IF jsonb_typeof(quota) IS DISTINCT FROM 'object' THEN
      RAISE EXCEPTION 'submit_task: quota is not an object' USING ERRCODE = '22023';
    END IF;
    IF (
      (SELECT array_agg(k) FROM jsonb_object_keys(quota) k)
        <@ ARRAY['account', 'class', 'estimatedTokens', 'risk', 'round']
      AND (SELECT array_agg(k) FROM jsonb_object_keys(quota) k)
        @> ARRAY['account', 'class', 'estimatedTokens']
      AND jsonb_typeof(quota->'account') = 'string'
      AND octet_length(quota->>'account') BETWEEN 1 AND 128
      AND jsonb_typeof(quota->'class') = 'string'
      AND octet_length(quota->>'class') BETWEEN 1 AND 128
      AND jsonb_typeof(quota->'estimatedTokens') = 'number'
      AND quota->>'estimatedTokens' ~ '^[0-9]+$'
      AND (NOT quota ? 'risk' OR quota->'risk' IN ('null', '"low"', '"high"'))
      AND (NOT quota ? 'round' OR (jsonb_typeof(quota->'round') = 'number'
        AND quota->>'round' ~ '^[0-9]+$'))
      AND jsonb_array_length(argv) = 2
    ) IS NOT TRUE THEN
      RAISE EXCEPTION 'submit_task: invalid quota assignment' USING ERRCODE = '22023';
    END IF;
    IF (quota->>'estimatedTokens')::numeric > 18446744073709551615
       OR (quota ? 'round' AND (quota->>'round')::numeric > 4294967295) THEN
      RAISE EXCEPTION 'submit_task: quota integer overflow' USING ERRCODE = '22023';
    END IF;
  END IF;
  o_task := 'cli-' || left(encode(sha256(convert_to(p_spec->>'idempotency_key', 'UTF8')), 'hex'), 16);
  o_attempt := o_task || '.a';
  p_spec := p_spec || jsonb_build_object('id', o_task);
  INSERT INTO tasks (id, idempotency_key, spec, max_attempts)
    VALUES (o_task, p_spec->>'idempotency_key', p_spec, 1) ON CONFLICT DO NOTHING;
  IF NOT FOUND THEN
    SELECT t.spec INTO known FROM tasks t WHERE t.idempotency_key = p_spec->>'idempotency_key';
    IF known IS DISTINCT FROM p_spec THEN
      RAISE EXCEPTION 'idempotency key % already names a different task', p_spec->>'idempotency_key'
        USING ERRCODE = '23505';
    END IF;
    SELECT a.id INTO o_attempt FROM attempts a WHERE a.task_id = o_task;
    o_duplicate := true;
    RETURN;
  END IF;
  INSERT INTO attempts (id, task_id) VALUES (o_attempt, o_task);
  INSERT INTO events (task_id, attempt_id, lease_epoch, from_status, to_status, reason, in_state_ms, since_submit_ms)
    VALUES (o_task, o_attempt, 0, NULL, 'queued', 'submit', 0, 0);
  o_duplicate := false;
END $$;

INSERT INTO schema_migrations (version, floor) VALUES (34, 9);
