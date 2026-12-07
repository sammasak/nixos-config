use std::collections::BTreeMap;

use exec_pool::Agent;
use exec_pool::quota::{
    Account, Budget, BudgetSource, ClassLimits, Decision, Limits, ParkReason, Policy, Request,
    Risk, Route, TaskQuota, Unit, Usage,
};

const NOW: &str = "2026-12-03T00:59:00Z";

const fn limits() -> Limits {
    Limits {
        max_tokens_per_class: 900,
        max_tokens_per_task: 900,
        max_tokens_per_turn: 500,
        max_tokens_per_round: 700,
        max_concurrency: 2,
        max_turns: 4,
        max_rounds: 3,
    }
}

fn policy() -> Policy {
    Policy {
        enabled: true,
        reserve_bps: 1_500,
        observation_max_age_secs: 3_600,
        burst_allowance_tokens: 850,
        accounts: BTreeMap::from([(
            "shared-chatgpt".to_owned(),
            Account {
                provider: "openai".to_owned(),
                budget: Some(Budget {
                    units: Unit::ProviderTokens,
                    source: BudgetSource::SupportedAllowance,
                    provenance: "native absolute allowance observation".to_owned(),
                    allowance: Some(1_000),
                    reset_period_secs: 3_600,
                    reset_timezone: "UTC".to_owned(),
                    valid_from: "2026-12-03T00:00:00Z".to_owned(),
                    reset_at: "2026-12-03T01:00:00Z".to_owned(),
                    observed_at: NOW.to_owned(),
                    usage_percent: Some(50),
                    exhausted: false,
                    reset_confirmed: true,
                }),
                max_concurrency: 3,
            },
        )]),
        routes: vec![Route {
            account: "shared-chatgpt".to_owned(),
            agent: Agent::Codex,
            model: "gpt-6-luna".to_owned(),
            qualified: true,
            max_risk: Risk::Low,
        }],
        classes: BTreeMap::from([(
            "review".to_owned(),
            ClassLimits {
                low_risk: limits(),
                high_risk: Limits {
                    max_tokens_per_class: 800,
                    max_tokens_per_task: 800,
                    max_tokens_per_turn: 400,
                    max_tokens_per_round: 600,
                    max_concurrency: 1,
                    max_turns: 2,
                    max_rounds: 1,
                },
            },
        )]),
    }
}

const fn request() -> Request<'static> {
    Request {
        account: "shared-chatgpt",
        class: "review",
        task: "task-1",
        agent: Agent::Codex,
        model: "gpt-6-luna",
        risk: Some(Risk::Low),
        turn: 1,
        round: 1,
        estimated_tokens: 100,
    }
}

fn evaluate(policy: &Policy, request: &Request<'_>, usage: &Usage) -> Decision {
    policy.evaluate(Some(request), Some(usage), NOW)
}

#[test]
fn disabled_is_explicit_bypass_even_without_inputs() {
    let mut policy = policy();
    policy.enabled = false;
    assert_eq!(policy.evaluate(None, None, "invalid"), Decision::Bypass);
}

#[test]
fn missing_request_usage_account_or_allowance_parks() {
    let policy = policy();
    assert_eq!(
        policy.evaluate(None, Some(&Usage::default()), NOW),
        Decision::Park(ParkReason::MissingRequest)
    );
    assert_eq!(
        policy.evaluate(Some(&request()), None, NOW),
        Decision::Park(ParkReason::MissingUsage)
    );
    let mut unknown = request();
    unknown.account = "alias-is-not-account-identity";
    assert_eq!(
        evaluate(&policy, &unknown, &Usage::default()),
        Decision::Park(ParkReason::UnknownAccount)
    );
    let mut no_allowance = policy;
    no_allowance
        .accounts
        .get_mut("shared-chatgpt")
        .expect("fixture account")
        .budget
        .as_mut()
        .expect("fixture budget")
        .allowance = None;
    assert_eq!(
        evaluate(&no_allowance, &request(), &Usage::default()),
        Decision::Park(ParkReason::UnknownBudget)
    );
}

#[test]
fn stale_exhausted_and_unconfirmed_reset_observations_park() {
    let mut stale = policy();
    stale.observation_max_age_secs = 60;
    stale
        .accounts
        .get_mut("shared-chatgpt")
        .expect("fixture account")
        .budget
        .as_mut()
        .expect("fixture budget")
        .observed_at = "2026-12-03T00:57:00Z".to_owned();
    assert_eq!(
        evaluate(&stale, &request(), &Usage::default()),
        Decision::Park(ParkReason::StaleObservation)
    );
    let mut exhausted = policy();
    exhausted
        .accounts
        .get_mut("shared-chatgpt")
        .expect("fixture account")
        .budget
        .as_mut()
        .expect("fixture budget")
        .exhausted = true;
    assert_eq!(
        evaluate(&exhausted, &request(), &Usage::default()),
        Decision::Park(ParkReason::Exhausted)
    );
    let mut unconfirmed = policy();
    unconfirmed
        .accounts
        .get_mut("shared-chatgpt")
        .expect("fixture account")
        .budget
        .as_mut()
        .expect("fixture budget")
        .reset_confirmed = false;
    assert_eq!(
        evaluate(&unconfirmed, &request(), &Usage::default()),
        Decision::Park(ParkReason::ResetDue)
    );
    let mut full_percentage = policy();
    full_percentage
        .accounts
        .get_mut("shared-chatgpt")
        .expect("fixture account")
        .budget
        .as_mut()
        .expect("fixture budget")
        .usage_percent = Some(100);
    assert_eq!(
        evaluate(&full_percentage, &request(), &Usage::default()),
        Decision::Park(ParkReason::Exhausted)
    );
}

#[test]
fn reserve_boundary_is_fifteen_percent_and_usage_percent_is_metadata() {
    let mut boundary_policy = policy();
    boundary_policy
        .classes
        .get_mut("review")
        .unwrap()
        .low_risk
        .max_tokens_per_turn = 900;
    boundary_policy
        .classes
        .get_mut("review")
        .unwrap()
        .low_risk
        .max_tokens_per_round = 900;
    let mut at_boundary = request();
    at_boundary.estimated_tokens = 850;
    assert_eq!(
        evaluate(&boundary_policy, &at_boundary, &Usage::default()),
        Decision::Admit {
            reserve_tokens: 850
        }
    );
    let mut over = at_boundary;
    over.estimated_tokens = 851;
    assert_eq!(
        evaluate(&boundary_policy, &over, &Usage::default()),
        Decision::Park(ParkReason::Exhausted)
    );
    let mut percentage_only = policy();
    let budget = percentage_only
        .accounts
        .get_mut("shared-chatgpt")
        .expect("fixture account")
        .budget
        .as_mut()
        .expect("fixture budget");
    budget.allowance = None;
    budget.usage_percent = Some(0);
    assert_eq!(
        evaluate(&percentage_only, &request(), &Usage::default()),
        Decision::Park(ParkReason::UnknownBudget)
    );
}

#[test]
fn account_concurrency_and_shared_aggregate_usage_are_enforced() {
    let too_many = Usage {
        account_concurrency: 3,
        ..Usage::default()
    };
    assert_eq!(
        evaluate(&policy(), &request(), &too_many),
        Decision::Park(ParkReason::LimitReached)
    );
    let aggregate = Usage {
        account_consumed: 700,
        account_reserved: 100,
        ..Usage::default()
    };
    assert_eq!(
        evaluate(&policy(), &request(), &aggregate),
        Decision::Park(ParkReason::Exhausted)
    );
}

#[test]
fn task_turn_round_and_class_limits_are_enforced() {
    for (field, expected) in [
        ("task", ParkReason::LimitReached),
        ("turn", ParkReason::LimitReached),
        ("round", ParkReason::LimitReached),
        ("class", ParkReason::LimitReached),
    ] {
        let mut usage = Usage::default();
        match field {
            "task" => usage.task_consumed = 850,
            "turn" => usage.turn_consumed = 450,
            "round" => usage.round_consumed = 650,
            _ => usage.class_consumed = 850,
        }
        assert_eq!(
            evaluate(&policy(), &request(), &usage),
            Decision::Park(expected)
        );
    }
    let mut too_many_turns = request();
    too_many_turns.turn = 5;
    assert_eq!(
        evaluate(&policy(), &too_many_turns, &Usage::default()),
        Decision::Park(ParkReason::LimitReached)
    );
    let mut round_policy = policy();
    round_policy.routes[0].max_risk = Risk::High;
    let mut too_many_rounds = request();
    too_many_rounds.round = 2;
    too_many_rounds.risk = None;
    assert_eq!(
        evaluate(&round_policy, &too_many_rounds, &Usage::default()),
        Decision::Park(ParkReason::LimitReached)
    );
}

#[test]
fn unknown_risk_uses_high_risk_limits() {
    let mut request = request();
    request.risk = None;
    assert_eq!(
        evaluate(&policy(), &request, &Usage::default()),
        Decision::Park(ParkReason::RouteUnqualified)
    );
    let mut low = request.clone();
    low.risk = Some(Risk::Low);
    assert_eq!(
        evaluate(&policy(), &low, &Usage::default()),
        Decision::Admit {
            reserve_tokens: 100
        }
    );
    let mut high_qualified = policy();
    high_qualified.routes[0].max_risk = Risk::High;
    assert_eq!(
        evaluate(&high_qualified, &request, &Usage::default()),
        Decision::Admit {
            reserve_tokens: 100
        }
    );
    request.estimated_tokens = 450;
    assert_eq!(
        evaluate(&high_qualified, &request, &Usage::default()),
        Decision::Park(ParkReason::LimitReached)
    );
}

#[test]
fn route_mismatch_and_unqualified_routes_never_fallback() {
    let mut mismatch = request();
    mismatch.model = "alias-that-may-resolve-elsewhere";
    assert_eq!(
        evaluate(&policy(), &mismatch, &Usage::default()),
        Decision::Park(ParkReason::RouteMismatch)
    );
    let mut unqualified = policy();
    unqualified.routes[0].qualified = false;
    assert_eq!(
        evaluate(&unqualified, &request(), &Usage::default()),
        Decision::Park(ParkReason::RouteUnqualified)
    );
    let mut unknown_estimate = request();
    unknown_estimate.estimated_tokens = 0;
    assert_eq!(
        evaluate(&policy(), &unknown_estimate, &Usage::default()),
        Decision::Park(ParkReason::UnknownEstimate)
    );
}

#[test]
fn arithmetic_overflow_and_linear_pacing_park() {
    let overflow = Usage {
        account_consumed: u64::MAX,
        ..Usage::default()
    };
    assert_eq!(
        evaluate(&policy(), &request(), &overflow),
        Decision::Park(ParkReason::Overflow)
    );
    let mut paced = policy();
    paced.burst_allowance_tokens = 0;
    paced
        .accounts
        .get_mut("shared-chatgpt")
        .unwrap()
        .budget
        .as_mut()
        .unwrap()
        .observed_at = "2026-12-03T00:01:00Z".to_owned();
    let mut expensive = request();
    expensive.estimated_tokens = 100;
    assert_eq!(
        paced.evaluate(
            Some(&expensive),
            Some(&Usage::default()),
            "2026-12-03T00:01:00Z"
        ),
        Decision::Park(ParkReason::Pacing)
    );
}

#[test]
fn strict_camel_case_json_rejects_unknown_fields_and_bad_percentages() {
    let value = serde_json::to_value(policy()).expect("serialize policy");
    assert!(value.get("reserveBps").is_some());
    assert!(value.get("reserve_bps").is_none());
    let mut extra = value.clone();
    extra
        .as_object_mut()
        .expect("serialized policy object")
        .insert("unlimited".to_owned(), serde_json::json!(true));
    assert!(serde_json::from_value::<Policy>(extra).is_err());
    let mut implicit_route = value;
    implicit_route["routes"][0]
        .as_object_mut()
        .expect("serialized route object")
        .remove("qualified");
    implicit_route["routes"][0]
        .as_object_mut()
        .expect("serialized route object")
        .remove("maxRisk");
    let implicit_route = serde_json::from_value::<Policy>(implicit_route).expect("policy route");
    assert!(!implicit_route.routes[0].qualified);
    assert_eq!(implicit_route.routes[0].max_risk, Risk::Low);
    let mut invalid = policy();
    invalid
        .accounts
        .get_mut("shared-chatgpt")
        .expect("fixture account")
        .budget
        .as_mut()
        .expect("fixture budget")
        .usage_percent = Some(101);
    assert_eq!(
        invalid.validate(),
        Err(exec_pool::quota::PolicyError::InvalidPercentage)
    );
}

#[test]
fn task_quota_defaults_risk_and_round_with_strict_camel_case_fields() {
    let quota: TaskQuota = serde_json::from_value(serde_json::json!({
        "account": "shared-chatgpt",
        "class": "review",
        "estimatedTokens": 100
    }))
    .expect("task quota");
    assert_eq!(quota.risk, None);
    assert_eq!(quota.round, 1);
    assert!(
        serde_json::from_value::<TaskQuota>(serde_json::json!({
            "account": "shared-chatgpt",
            "class": "review",
            "estimated_tokens": 100
        }))
        .is_err()
    );
}

#[test]
fn provider_allowance_and_operator_proxy_units_cannot_be_confused() {
    let mut wrong_unit = policy();
    wrong_unit
        .accounts
        .get_mut("shared-chatgpt")
        .expect("fixture account")
        .budget
        .as_mut()
        .expect("fixture budget")
        .units = Unit::TokenProxy;
    assert_eq!(
        wrong_unit.validate(),
        Err(exec_pool::quota::PolicyError::InvalidBudget)
    );
    let mut operator_tokens = policy();
    let budget = operator_tokens
        .accounts
        .get_mut("shared-chatgpt")
        .expect("fixture account")
        .budget
        .as_mut()
        .expect("fixture budget");
    budget.source = BudgetSource::OperatorBudget;
    assert_eq!(
        operator_tokens.validate(),
        Err(exec_pool::quota::PolicyError::InvalidBudget)
    );
    let mut valid_proxy = policy();
    let budget = valid_proxy
        .accounts
        .get_mut("shared-chatgpt")
        .expect("fixture account")
        .budget
        .as_mut()
        .expect("fixture budget");
    budget.source = BudgetSource::OperatorBudget;
    budget.units = Unit::TokenProxy;
    assert_eq!(valid_proxy.validate(), Ok(()));
}

#[test]
fn observation_only_percentage_is_valid_metadata_but_never_an_allowance() {
    let mut observation = policy();
    let budget = observation
        .accounts
        .get_mut("shared-chatgpt")
        .expect("fixture account")
        .budget
        .as_mut()
        .expect("fixture budget");
    budget.source = BudgetSource::ObservationOnly;
    budget.units = Unit::Unknown;
    budget.allowance = None;
    budget.usage_percent = Some(42);
    assert_eq!(observation.validate(), Ok(()));
    let json = serde_json::to_value(&observation).expect("serialize observation policy");
    assert_eq!(
        json["accounts"]["shared-chatgpt"]["budget"]["source"],
        "observationOnly"
    );
    assert_eq!(
        json["accounts"]["shared-chatgpt"]["budget"]["units"],
        "unknown"
    );
    assert_eq!(
        evaluate(&observation, &request(), &Usage::default()),
        Decision::Park(ParkReason::UnknownBudget)
    );

    let budget = observation
        .accounts
        .get_mut("shared-chatgpt")
        .expect("fixture account")
        .budget
        .as_mut()
        .expect("fixture budget");
    budget.usage_percent = Some(100);
    assert_eq!(
        evaluate(&observation, &request(), &Usage::default()),
        Decision::Park(ParkReason::Exhausted)
    );

    let budget = observation
        .accounts
        .get_mut("shared-chatgpt")
        .expect("fixture account")
        .budget
        .as_mut()
        .expect("fixture budget");
    budget.allowance = Some(1_000);
    assert_eq!(
        observation.validate(),
        Err(exec_pool::quota::PolicyError::InvalidBudget)
    );
}

#[test]
fn reset_window_must_fit_the_declared_positive_period() {
    let mut invalid_period = policy();
    invalid_period
        .accounts
        .get_mut("shared-chatgpt")
        .expect("fixture account")
        .budget
        .as_mut()
        .expect("fixture budget")
        .reset_period_secs = 3_599;
    assert_eq!(
        invalid_period.validate(),
        Err(exec_pool::quota::PolicyError::InvalidBudget)
    );
    let mut missing_zone = policy();
    missing_zone
        .accounts
        .get_mut("shared-chatgpt")
        .expect("fixture account")
        .budget
        .as_mut()
        .expect("fixture budget")
        .reset_timezone = " ".to_owned();
    assert_eq!(
        missing_zone.validate(),
        Err(exec_pool::quota::PolicyError::InvalidBudget)
    );
}

#[test]
fn turn_and_round_ordinals_are_one_based() {
    let mut zero_turn = request();
    zero_turn.turn = 0;
    assert_eq!(
        evaluate(&policy(), &zero_turn, &Usage::default()),
        Decision::Park(ParkReason::LimitReached)
    );
    let mut zero_round = request();
    zero_round.round = 0;
    assert_eq!(
        evaluate(&policy(), &zero_round, &Usage::default()),
        Decision::Park(ParkReason::LimitReached)
    );
}
