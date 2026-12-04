use std::collections::{BTreeMap, BTreeSet};
use std::str::FromStr;

use jiff::Timestamp;
use serde::{Deserialize, Serialize};

use crate::Agent;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Policy {
    pub enabled: bool,
    #[serde(default = "default_reserve_bps")]
    pub reserve_bps: u16,
    pub observation_max_age_secs: u64,
    #[serde(default)]
    pub burst_allowance_tokens: u64,
    pub accounts: BTreeMap<String, Account>,
    pub routes: Vec<Route>,
    pub classes: BTreeMap<String, ClassLimits>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Account {
    pub provider: String,
    pub budget: Option<Budget>,
    pub max_concurrency: u32,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub enum BudgetSource {
    SupportedAllowance,
    OperatorBudget,
    ObservationOnly,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub enum Unit {
    ProviderTokens,
    TokenProxy,
    Unknown,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Budget {
    pub units: Unit,
    pub source: BudgetSource,
    pub provenance: String,
    pub allowance: Option<u64>,
    pub reset_period_secs: u64,
    pub reset_timezone: String,
    pub valid_from: String,
    pub reset_at: String,
    pub observed_at: String,
    pub usage_percent: Option<u8>,
    pub exhausted: bool,
    pub reset_confirmed: bool,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Route {
    pub account: String,
    pub agent: Agent,
    pub model: String,
    #[serde(default)]
    pub qualified: bool,
    #[serde(default)]
    pub max_risk: Risk,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct ClassLimits {
    pub low_risk: Limits,
    pub high_risk: Limits,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Limits {
    pub max_tokens_per_class: u64,
    pub max_tokens_per_task: u64,
    pub max_tokens_per_turn: u64,
    pub max_tokens_per_round: u64,
    pub max_concurrency: u32,
    pub max_turns: u32,
    pub max_rounds: u32,
}

#[derive(Debug, Default, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub enum Risk {
    #[default]
    Low,
    High,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct TaskQuota {
    pub account: String,
    pub class: String,
    pub estimated_tokens: u64,
    #[serde(default)]
    pub risk: Option<Risk>,
    #[serde(default = "default_round")]
    pub round: u32,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Request<'a> {
    pub account: &'a str,
    pub class: &'a str,
    pub task: &'a str,
    pub agent: Agent,
    pub model: &'a str,
    pub risk: Option<Risk>,
    pub turn: u32,
    pub round: u32,
    pub estimated_tokens: u64,
}

#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct Usage {
    pub account_consumed: u64,
    pub account_reserved: u64,
    pub account_concurrency: u32,
    pub class_consumed: u64,
    pub class_reserved: u64,
    pub class_concurrency: u32,
    pub task_consumed: u64,
    pub task_reserved: u64,
    pub turn_consumed: u64,
    pub turn_reserved: u64,
    pub round_consumed: u64,
    pub round_reserved: u64,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ParkReason {
    MissingRequest,
    MissingUsage,
    UnknownAccount,
    UnknownBudget,
    UnknownEstimate,
    StaleObservation,
    ResetDue,
    InvalidTimestamp,
    Exhausted,
    RouteUnqualified,
    RouteMismatch,
    UnknownClass,
    LimitReached,
    Pacing,
    Overflow,
    InvalidPolicy,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Decision {
    Bypass,
    Park(ParkReason),
    Admit { reserve_tokens: u64 },
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PolicyError {
    InvalidReserve,
    InvalidFreshness,
    EmptyKey,
    InvalidProvider,
    InvalidRoute,
    DuplicateRoute,
    InvalidLimits,
    InvalidBudget,
    InvalidTimestamp,
    InvalidPercentage,
}

impl Policy {
    #[doc = "# Errors"]
    #[doc = "Returns `PolicyError` when the policy contains an invalid reserve, key, route, limit, budget, or timestamp."]
    pub fn validate(&self) -> Result<(), PolicyError> {
        if self.reserve_bps > 10_000 {
            return Err(PolicyError::InvalidReserve);
        }
        if self.enabled && self.observation_max_age_secs == 0 {
            return Err(PolicyError::InvalidFreshness);
        }
        if self.accounts.keys().any(String::is_empty) || self.classes.keys().any(String::is_empty) {
            return Err(PolicyError::EmptyKey);
        }
        let mut routes = BTreeSet::new();
        for route in &self.routes {
            if route.account.is_empty() || route.model.trim().is_empty() {
                return Err(PolicyError::InvalidRoute);
            }
            if !routes.insert((route.account.as_str(), route.agent, route.model.as_str())) {
                return Err(PolicyError::DuplicateRoute);
            }
        }
        for class in self.classes.values() {
            for limits in [&class.low_risk, &class.high_risk] {
                if limits.max_tokens_per_class == 0
                    || limits.max_tokens_per_task == 0
                    || limits.max_tokens_per_turn == 0
                    || limits.max_tokens_per_round == 0
                    || limits.max_concurrency == 0
                    || limits.max_turns == 0
                    || limits.max_rounds == 0
                {
                    return Err(PolicyError::InvalidLimits);
                }
            }
        }
        for account in self.accounts.values() {
            if account.max_concurrency == 0 {
                return Err(PolicyError::InvalidLimits);
            }
            if account.provider.trim().is_empty() || account.provider.len() > 128 {
                return Err(PolicyError::InvalidProvider);
            }
            if let Some(budget) = &account.budget {
                validate_budget(budget)?;
            }
        }
        Ok(())
    }

    #[must_use]
    pub fn evaluate(
        &self,
        request: Option<&Request<'_>>,
        usage: Option<&Usage>,
        now: &str,
    ) -> Decision {
        if !self.enabled {
            return Decision::Bypass;
        }
        let Some(request) = request else {
            return Decision::Park(ParkReason::MissingRequest);
        };
        let Some(usage) = usage else {
            return Decision::Park(ParkReason::MissingUsage);
        };
        if self.validate().is_err() {
            return Decision::Park(ParkReason::InvalidPolicy);
        }
        let (account, budget, limits) = match self.route_limits(request) {
            Ok(parts) => parts,
            Err(reason) => return Decision::Park(reason),
        };
        if budget.exhausted || budget.usage_percent == Some(100) {
            return Decision::Park(ParkReason::Exhausted);
        }
        if !budget.reset_confirmed {
            return Decision::Park(ParkReason::ResetDue);
        }
        let Some(allowance) = budget.allowance else {
            return Decision::Park(ParkReason::UnknownBudget);
        };
        let window = match active_window(budget, now, self.observation_max_age_secs) {
            Ok(window) => window,
            Err(reason) => return Decision::Park(reason),
        };
        if let Err(reason) = check_usage(request, usage, account, limits) {
            return Decision::Park(reason);
        }
        if let Err(reason) = check_budget(self, request, usage, allowance, window) {
            return Decision::Park(reason);
        }
        Decision::Admit {
            reserve_tokens: request.estimated_tokens,
        }
    }

    fn route_limits<'a>(
        &'a self,
        request: &Request<'_>,
    ) -> Result<(&'a Account, &'a Budget, &'a Limits), ParkReason> {
        let account = self
            .accounts
            .get(request.account)
            .ok_or(ParkReason::UnknownAccount)?;
        let budget = account.budget.as_ref().ok_or(ParkReason::UnknownBudget)?;
        let route = self
            .routes
            .iter()
            .find(|route| {
                route.account == request.account
                    && route.agent == request.agent
                    && route.model == request.model
            })
            .ok_or(ParkReason::RouteMismatch)?;
        if !route.qualified {
            return Err(ParkReason::RouteUnqualified);
        }
        let risk = request.risk.unwrap_or(Risk::High);
        if risk > route.max_risk {
            return Err(ParkReason::RouteUnqualified);
        }
        let class = self
            .classes
            .get(request.class)
            .ok_or(ParkReason::UnknownClass)?;
        let limits = match request.risk {
            Some(Risk::Low) => &class.low_risk,
            Some(Risk::High) | None => &class.high_risk,
        };
        Ok((account, budget, limits))
    }
}

#[derive(Debug, Clone, Copy)]
struct Window {
    elapsed_secs: u64,
    duration_secs: u64,
}

fn active_window(budget: &Budget, now: &str, max_age_secs: u64) -> Result<Window, ParkReason> {
    let now = Timestamp::from_str(now).map_err(|_| ParkReason::InvalidTimestamp)?;
    let valid_from = parse_time(&budget.valid_from).ok_or(ParkReason::InvalidTimestamp)?;
    let reset_at = parse_time(&budget.reset_at).ok_or(ParkReason::InvalidTimestamp)?;
    let observed_at = parse_time(&budget.observed_at).ok_or(ParkReason::InvalidTimestamp)?;
    let (now, start, reset, observed) = (
        now.as_second(),
        valid_from.as_second(),
        reset_at.as_second(),
        observed_at.as_second(),
    );
    if now >= reset {
        return Err(ParkReason::ResetDue);
    }
    if now < start || observed < start {
        return Err(ParkReason::InvalidTimestamp);
    }
    let age = now
        .checked_sub(observed)
        .and_then(|v| u64::try_from(v).ok())
        .ok_or(ParkReason::StaleObservation)?;
    if age > max_age_secs {
        return Err(ParkReason::StaleObservation);
    }
    let duration_secs = reset
        .checked_sub(start)
        .and_then(|v| u64::try_from(v).ok())
        .filter(|v| *v > 0)
        .ok_or(ParkReason::InvalidTimestamp)?;
    let elapsed_secs = now
        .checked_sub(start)
        .and_then(|v| u64::try_from(v).ok())
        .ok_or(ParkReason::InvalidTimestamp)?;
    Ok(Window {
        elapsed_secs,
        duration_secs,
    })
}

fn check_usage(
    request: &Request<'_>,
    usage: &Usage,
    account: &Account,
    limits: &Limits,
) -> Result<(), ParkReason> {
    if request.estimated_tokens == 0 {
        return Err(ParkReason::UnknownEstimate);
    }
    if usage.account_concurrency >= account.max_concurrency
        || usage.class_concurrency >= limits.max_concurrency
        || request.turn == 0
        || request.turn > limits.max_turns
        || request.round == 0
        || request.round > limits.max_rounds
        || exceeds(
            usage.class_consumed,
            usage.class_reserved,
            request.estimated_tokens,
            limits.max_tokens_per_class,
        )
        || exceeds(
            usage.task_consumed,
            usage.task_reserved,
            request.estimated_tokens,
            limits.max_tokens_per_task,
        )
        || exceeds(
            usage.turn_consumed,
            usage.turn_reserved,
            request.estimated_tokens,
            limits.max_tokens_per_turn,
        )
        || exceeds(
            usage.round_consumed,
            usage.round_reserved,
            request.estimated_tokens,
            limits.max_tokens_per_round,
        )
    {
        return Err(ParkReason::LimitReached);
    }
    Ok(())
}

fn check_budget(
    policy: &Policy,
    request: &Request<'_>,
    usage: &Usage,
    allowance: u64,
    window: Window,
) -> Result<(), ParkReason> {
    let safe = safe_budget(allowance, policy.reserve_bps).ok_or(ParkReason::Overflow)?;
    let cap = paced_cap(safe, window, policy.burst_allowance_tokens).ok_or(ParkReason::Overflow)?;
    let committed = usage
        .account_consumed
        .checked_add(usage.account_reserved)
        .and_then(|v| v.checked_add(request.estimated_tokens))
        .ok_or(ParkReason::Overflow)?;
    if committed > safe {
        return Err(ParkReason::Exhausted);
    }
    if committed > cap {
        return Err(ParkReason::Pacing);
    }
    Ok(())
}

fn safe_budget(allowance: u64, reserve_bps: u16) -> Option<u64> {
    let spendable_bps = 10_000_u16.checked_sub(reserve_bps)?;
    u128::from(allowance)
        .checked_mul(u128::from(spendable_bps))?
        .checked_div(10_000)?
        .try_into()
        .ok()
}

fn paced_cap(safe_budget: u64, window: Window, burst_allowance: u64) -> Option<u64> {
    let paced: u64 = u128::from(safe_budget)
        .checked_mul(u128::from(window.elapsed_secs))?
        .checked_div(u128::from(window.duration_secs))?
        .try_into()
        .ok()?;
    paced
        .checked_add(burst_allowance)
        .map(|v| v.min(safe_budget))
}

fn validate_budget(budget: &Budget) -> Result<(), PolicyError> {
    if budget.provenance.trim().is_empty()
        || budget.provenance.len() > 256
        || budget.reset_period_secs == 0
        || budget.reset_timezone.trim().is_empty()
        || budget.reset_timezone.len() > 128
    {
        return Err(PolicyError::InvalidBudget);
    }
    if budget.usage_percent.is_some_and(|p| p > 100) {
        return Err(PolicyError::InvalidPercentage);
    }
    let correct_unit = match (budget.source, budget.units) {
        (BudgetSource::SupportedAllowance, Unit::ProviderTokens)
        | (BudgetSource::OperatorBudget, Unit::TokenProxy) => true,
        (BudgetSource::ObservationOnly, Unit::Unknown) => budget.allowance.is_none(),
        _ => false,
    };
    if !correct_unit {
        return Err(PolicyError::InvalidBudget);
    }
    let (Some(from), Some(reset), Some(observed)) = (
        parse_time(&budget.valid_from),
        parse_time(&budget.reset_at),
        parse_time(&budget.observed_at),
    ) else {
        return Err(PolicyError::InvalidTimestamp);
    };
    let period = reset
        .as_second()
        .checked_sub(from.as_second())
        .and_then(|value| u64::try_from(value).ok());
    if period.is_none_or(|value| value > budget.reset_period_secs)
        || from.as_second() >= reset.as_second()
        || observed.as_second() < from.as_second()
    {
        return Err(PolicyError::InvalidBudget);
    }
    Ok(())
}

fn parse_time(value: &str) -> Option<Timestamp> {
    Timestamp::from_str(value).ok()
}

fn exceeds(consumed: u64, reserved: u64, next: u64, limit: u64) -> bool {
    consumed
        .checked_add(reserved)
        .and_then(|v| v.checked_add(next))
        .is_none_or(|v| v > limit)
}

const fn default_reserve_bps() -> u16 {
    1_500
}

const fn default_round() -> u32 {
    1
}
