# System Design: Email Service (Gmail)
**Difficulty**: `SDE-III`

## Prompt
> "Design an email service for 200 million daily users: send and receive mail with the rest of the internet, organise it, search it, and never lose a message."

## Try it first (45 min)
1. When exactly may your server tell another server "message accepted"?
2. A remote server times out after you sent the whole message. Was it delivered, and what do you do?
3. How do you store one message sent to 500 people in your own service?
4. How do you keep a phone and a laptop in sync, and how do you stop forged senders?

Then compare with [design.md](./design.md).
