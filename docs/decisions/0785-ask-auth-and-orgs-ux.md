# 0785 Public assistant preview and workspace sign-up

## Context

Visitors met a login redirect before they could see what Ask Kestrel covers. The plan links assumed an existing account. A slow saved-answer read obscured the sign-in action.

## Decision

Expose only the assistant landing page through the public route wrapper. Use the same static questions in the drawer. Keep chat deep links and model calls authenticated. Show sign-in during public cache reads and bound saved reads to five seconds. Derive chat titles locally from the question and page subject.

Use Click’s existing OAuth callback and validated return path for registration. Keep email registration on Click in a separate tab. Show workflows without client records, compare pilot plans and send buyers to sign-up. Direct buyer questions to hello@kestrel.joinclick.co.

## Consequence

A visitor can inspect examples without spending a model request. A slow history request offers retry. Email registrants return to the original tab to sign in with their selected plan.
