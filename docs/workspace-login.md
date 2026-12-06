# Workspace sign-in

Enter the exact workspace name supplied by your administrator. Workspace names
are matched case-sensitively, including leading and trailing whitespace, exactly
as registered. Email validation follows the existing API rules.

A fixed, non-secret bcrypt dummy hash causes missing accounts to perform a
password verification at the normal default work factor. This reduces a timing
signal; database/cache behavior and different stored hash costs can still differ,
so this is not a constant-time guarantee.

Login throttling is not currently wired. The existing limiter module is unused;
production deployment needs a shared atomic limiter and an explicit trusted
proxy/client-IP policy before treating login brute-force protection as complete.
