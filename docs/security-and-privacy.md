# Security, privacy and ethics

## Authentication

Users log in through Keycloak with OAuth 2.0 Authorization Code flow and PKCE. Gamenight never sees the
password. Each backend service verifies the access token itself: RS256 signature against Keycloak's
public keys, expiry, and issuer.

![Login with PKCE, and how a service checks the token](images/login.svg)

## Authorization

| Action | Required |
| --- | --- |
| View or create game nights | Any logged-in user |
| View and create nominations, vote, open the live stream | Role `host` or `member` |
| Withdraw a nomination | Its owner, or role `host` |
| Read or change an individual vote | Only the voter |

Creating game nights is deliberately open to every logged-in user, so that anyone can suggest a date. IT JUST SEEMS LIKE A JUSTIFICATION, DO YOU WANT TO KEEP IT LIKE THIS?

The user's identity always comes from the token, never from the request body, so users cannot vote or
nominate as someone else.

## SQL injection

- User input reaches the database only through SQLAlchemy, which sends values as bound parameters.
- Pydantic checks types and lengths first. UUIDs and integers are parsed, not passed on as text.
- The few SQL strings built in code contain only the schema name, which comes from server configuration.

## Cross-site scripting (XSS)

- React escapes all values it renders, and the frontend never uses `dangerouslySetInnerHTML`.
- Game names are fetched from Steam by the server. Clients send only a Steam app ID, and unknown fields
  in nominations and votes are rejected.
- Event types and IDs in the live stream are validated, so line breaks cannot be used to inject events.

## Personal data (GDPR)

| Data | Where | Why | Visible to |
| --- | --- | --- | --- |
| Username, name, email, password hash | Keycloak | Login | Administrators |
| Creator's username | `game_nights` | Show who is hosting | Logged-in users |
| User ID and username | `nominations` | Show who nominated, enforce the limit | Members |
| User ID and choice | `votes` | Enforce one vote per user | Only totals are shared |

How the privacy principles are applied:

- **Minimization:** the services store no email address or real name, and `voting-service` stores a user
  ID but no username.
- **Confidentiality:** the API and live events expose vote totals, never who voted for what.
- **Third parties:** Steam receives search terms and app IDs from the server, but no user information.
- **User control:** users can withdraw their own votes and nominations through the API, which deletes the
  rows. The frontend has no buttons for this yet.
- **Consent:** the data is only used to provide the service the user logs in to use, with no tracking or
  marketing, so we do not ask for separate consent. Accounts are created by an administrator, since
  self-registration is off. There is no privacy notice telling users what is stored yet. IM PRETTY SURE WE NEED TO ACTUALLY ADD THIS TO THE FRONTEND OR SOMETHING. THIS IS ESPECIALLY TRUE IF WE ADD A WAY TO REGISTER FOR THE WEBSITE. 

## Ethical considerations

- **Votes are confidential, not fully anonymous.** Database administrators can link a vote to a user.
  In a small group, watching the totals change live can also reveal who voted for what. Showing results
  only after voting closes would prevent this, at the cost of the live experience.
- **Social pressure.** Visible running totals can push people towards the leading game, and nominations
  show who made them. We accept this because the group knows each other and the stakes are low for this specific use case.
- **Location and habits.** A game night reveals where and when people meet, and every logged-in user can
  see all nights. The application therefore suits one trusted group, not several unrelated ones.
- **Reliance on Steam.** Only games on Steam can be nominated, which excludes console and board games and
  favours one commercial platform.

## Known limitations

- Game nights cannot be removed yet. The intended rule is that users can remove their own nights but not
  others', and `game-night-service` has no delete endpoint. WE MIGHT WANT TO ADD THIS OR PRETEND THAT WE INTENDED FOR THIS TO BE THE CASE.
- There is no function to export or delete all data about a user, and no retention period. Deleting a
  Keycloak account leaves the user's rows in the service databases.
- Tokens are kept in `localStorage`, where an XSS flaw could read them, and no Content-Security-Policy
  header is set.
- The token's audience is not checked unless `KEYCLOAK_AUDIENCE` is set, which it currently is not.
- The login requests the `email` scope although the application does not use it.
- The passwords in `docker-compose.yml` and `infra/keycloak` are for local development only.
