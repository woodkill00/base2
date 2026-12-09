'use strict';
const BROWSER = Object.freeze([
  'unbound_denied','first_bound_portal_loaded','first_bound_form_located','first_bound_post_prepared',
  'first_bound_post_returned','first_bound_deny_confirmed','missing_factor_denied','wrong_factor_denied','admin_denied',
  'owner_a_admitted','owner_b_admitted','standalone_signin_passed',
]);
const required = ['canonical_invoked','canonical_mfa_required'];
const authenticated = [...required,'canonical_mfa_completed','canonical_refresh_retired'];
const owner = [...authenticated,'canonical_owner_confirmed','canonical_owner_witness'];
const PORTAL = Object.freeze([
  'm1_tls_fixture_ready',
  ...required,'canonical_mfa_omitted','canonical_denied',
  ...required,'canonical_mfa_code_denied','canonical_denied',
  ...authenticated,'canonical_wrong_owner_role','canonical_denied',
  ...owner,...owner,
  'm1_tls_fixture_stopped',
]);

function verifiedPrefix(raw, expected, failurePrefix) {
  if (typeof raw !== 'string' || raw.length > 4096 || (!raw.endsWith('\n') && raw !== ''))
    return {count:0,valid:false};
  const rows = raw === '' ? [] : raw.slice(0,-1).split('\n');
  let i=0;
  while(i<rows.length && i<expected.length && rows[i]===expected[i])i++;
  const reservedFailure = failurePrefix && i===rows.length-1 &&
    expected.slice(i,i+1).map(stage=>failurePrefix+(stage.startsWith('first_bound_') ? 'missing_factor_denied' : stage)).includes(rows[i]);
  return {count:i,valid:i===rows.length||!!reservedFailure};
}

// Caller supplies actual bounded process return codes and proven owned cleanup,
// not content from the browser. Never return raw strings from either child.
function adjudicate(browser, portal, browserExit, portalExit, ownedCleanup) {
 const b=verifiedPrefix(browser,BROWSER,'failed_');
 const p=verifiedPrefix(portal,PORTAL,null);
 const status = b.valid && p.valid && b.count===BROWSER.length && p.count===PORTAL.length &&
    browserExit===0 && portalExit===0 && ownedCleanup===true ? 'passed' : 'failed';
 return {status,browser_completed:BROWSER.slice(0,b.count),
    portal_completed_stages:p.count,owned_cleanup:ownedCleanup===true};
}

module.exports = {adjudicate};
