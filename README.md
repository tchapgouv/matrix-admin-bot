# Matrix Admin Bot

Matrix Admin Bot is a command-line bot for Matrix server administration tasks.

## Currently available commands

- `!server_notice` - Send server notices to users
- `!reset_password` - Reset user passwords
- `!deactivate` - Deactivate user accounts
- `!reactivate` - Reactivate user accounts
- `!ping` - Ask all bots to reply to this command
- `!account_validity` - Manage account validity periods (needs [`email_account_validity` module](https://github.com/tchapgouv/synapse-email-account-validity))
- `!room_details` - Return the details of a room
- `!room_state` - Return the state of a room
- `!lock` - Locks a user
- `!unlock` - Unlocks a user 
- `!add_email` - Adds an email to user with mxid
- `!remove_email` - Removes an email from a user
- `!memberships` - Gets the room memberships of users
- `!replace_email` - Replace an email for a user
- `!replace_displayname` - Replace the displayname for a user
- `!user` - Get sessions and information on users
- `!remove_upstream_oauth_links` - Remove all upstream OAuth links for a user
- `!policy_add` - Add a value to a list of the MAS policy data, on a given homeserver (e.g. `!policy_add registration.allowed_usernames ^agent- example.org`). The policy key is a dotted path; only the bot of the target homeserver executes the command. Values that would break the policy regex engine are rejected
- `!policy_remove` - Remove a value from a list of the MAS policy data, on a given homeserver (e.g. `!policy_remove registration.allowed_usernames ^agent- example.org`)
- `!policy_get` - Get the value of any key of the MAS policy data: every bot sharing the admin room reports the value of its own homeserver
- `!account_validity` - Sets the account expiration timestamp to 180 days (6 months) from now
- `!list_pat` List the all active PATs or for specific users.
- `!add_pat` - Add a PAT for a specific user/email
- `!revoke_pat` - Revoke the PATs of a specific user/email.


## Configuration

The bot is configured using a TOML file (`config.toml`). Here's an explanation of the available configuration options:

### Basic Configuration

```toml
homeserver = "http://127.0.0.1:8008"    # Matrix homeserver URL
identity_server = "http://127.0.0.1"     # Identity server URL
bot_username = "admin"                   # Bot username
bot_password = "***"                     # Bot password
mas_base_url = "http://127.0.0.1:8080"   # Matrix Authentication Service URL
mas_access_token = "***"                 # Matrix Authentication Service PAT to access Admin API
server_notice_limit = 100                # Limit of users to retrieve per request in the server notice
server_notice_nb_workers = 4             # Number of workers to use in the server notice


# Set to true for the primary bot instance
# Set to false for secondary instances if you have multiple bots in one admin room
is_coordinator = true

# List of room IDs where the bot is allowed to operate
# If no rooms is specified, any room can be used
allowed_room_ids = [
  "!tBprUmUcgXAdErtpA:example.org",
]
```

### Two-Factor Authentication

The bot uses TOTP (Time-based One-Time Password) for secure authentication.
You need to specify a TOTP seed per user. Only users with a TOTP defined are
allowed to use the bot.


```toml
[totps]
"@john:example.org" = "AAAAAAAABBBBBBBBCCCCCCCCDDDDDDDD"
"@jack:example.org" = "EEEEEEEEFFFFFFFFGGGGGGGGHHHHHHHH"
```

### Role-Based Access Control

Configure user roles to control access to commands:

```toml
# If no roles are defined, all users defined in `totps` have access to all commands

# Admin role with access to all commands
[roles.admin]
all_commands = true
user_ids = ["@john:example.org"]

# Limited role with access to specific commands only
[roles.resetpwdonly]
allowed_commands = ["ResetPasswordCommand"]
user_ids = ["@jack:example.org"]

# Limited role where other users can interact with the command
# Useful for bots
[roles.bot]
allowed_commands = ["ResetPasswordCommand"]
allow_other_users_interaction = true
user_ids = ["@bot:example.org"]
```

## Docker Deployment

The bot is available as a Docker image at `ghcr.io/tchapgouv/matrix-admin-bot`.

### Running with Docker

```bash
docker run --rm --name matrix-admin-bot \
           --mount type=bind,src="/path/to/data/folder",dst="/data" \
           --network=host \
           ghcr.io/tchapgouv/matrix-admin-bot:latest
```

Notes:
- Mount your local configuration directory to `/data` inside the container
- The container expects `config.toml` to be in the mounted `/data` directory
- Use `--network=host` when your configuration references `localhost` or `127.0.0.1`
- For production use, consider setting a specific version tag instead of `latest`

## Usage

Once the bot is running and joined to an authorized room:

1. Invoke a command with the proper syntax (e.g., `!server_notice`)
2. Follow the interactive prompts to complete the action
3. Authenticate with your TOTP code when requested

For detailed command help, use the `help` parameter (e.g., `!server_notice help`)


## Contributing


#### Install uv
This project is managed by uv.

Please proceed to the installation of uv
https://docs.astral.sh/uv/getting-started/installation/

#### Install dependencies

```bash
uv sync
source .venv/bin/activate
```

#### Run the tests
```bash
uv run --frozen pytest --cov
```

#### Execute the code analysis

```bash
uv run --frozen basedpyright
uv run --frozen ruff check
```

#### Format your code

```bash
uv run --frozen ruff format
```
