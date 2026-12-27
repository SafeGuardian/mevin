# Bots in Telegram and Slack

Each Mevin bot can have its own Telegram bot and its own Slack app. Different bots do different work and post to
different channels.

- **Talking to a bot.** Write to it in a direct message. In a group or a channel, mention it (`@news_bot …` in
  Telegram, `@Новости …` in Slack) or reply to its message. In Slack the bot then answers everything in that thread.
  Each conversation is a chat of the bot in Mevin; `/new` starts a new one.
- **Who may write.** Only the people whose ids are listed in the bot's settings. Anyone else gets their id in the
  reply, so you can add them.
- **Posting.** The bot gets the `social_post` tool for the channels you gave it, for example a news channel in
  Telegram and a releases channel in Slack.
- **Reports.** The results of the bot's scheduled runs go to its report channel, when one is set.

Telegram needs only the core packages. Slack needs the extra:

```sh
~/.local/share/mevin/venv/bin/pip install 'mevin[socials]'
```

## Setting up

Put the tokens in the vault first (**Vault**, kind "token"). In the bot's settings (**Bots → the bot**) pick them
by name, list the people's ids and the channels, and save. The connection starts within 15 seconds; the line
under the fields shows its state.

Channels are written one per line: `name platform id`, for example

```text
news telegram -1001234567890
releases slack C0123456789
```

### Telegram

1. Create a bot with [@BotFather](https://t.me/BotFather) (`/newbot`) and save its token in the vault.
2. To post to a channel, add the bot to it as an administrator. The channel id starts with `-100`.
3. In groups, Telegram's privacy mode passes the bot only commands (`/cmd@news_bot`) and replies to its messages,
   not `@news_bot` mentions. For mentions, turn privacy off in @BotFather (`/setprivacy` → the bot → `Disable`), then
   remove the bot from the group and add it again. Mevin still answers only messages that mention, command or reply to it.

Use a separate token for each bot. The main Mevin Telegram bot (**Settings → Telegram**) must use a different
token: two programs cannot read one bot's messages.

### Slack

1. Create an app at [api.slack.com/apps](https://api.slack.com/apps) → **From a manifest** and paste:

   ```yaml
   display_information:
     name: Новости
   features:
     bot_user:
       display_name: Новости
       always_online: true
     app_home:
       messages_tab_enabled: true
       messages_tab_read_only_enabled: false
   oauth_config:
     scopes:
       bot:
         - app_mentions:read
         - chat:write
         - channels:history
         - groups:history
         - im:history
   settings:
     event_subscriptions:
       bot_events:
         - app_mention
         - message.channels
         - message.groups
         - message.im
     socket_mode_enabled: true
   ```

2. **Basic Information → App-Level Tokens:** create a token with the `connections:write` scope. It starts with
   `xapp-`.
3. **Install App:** install it to the workspace and copy the bot token (`xoxb-`).
4. Save both tokens in the vault and pick them in the bot's settings. People's ids (`U…`) are in their Slack
   profile → **Copy member ID**; a channel's id (`C…`) is at the bottom of the channel's details.
5. Invite the bot to the channels it should read or post to: `/invite @Новости`.

Socket Mode needs no public address: Mevin connects to Slack itself.

## Security

Messages from Telegram and Slack are the words of the people you allowed; treat what they quote or forward as
untrusted. A bot's access to secrets and MCP servers is still set by its own lists. Only the panel can change a
bot's Telegram and Slack settings.
