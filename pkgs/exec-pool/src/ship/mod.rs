//! The pool shipper: what happens between a session's parked turn and its merged pull request; docs/records/execution-pool-contract.md, Shipping.
pub mod decide;
pub mod evidence;
pub mod github;
pub mod grade;
pub mod ledger;
pub mod metrics;
pub mod refill;
