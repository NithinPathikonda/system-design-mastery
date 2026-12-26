# LLM Application Security

## In one minute
A language model cannot reliably separate **instructions** from **data**. So any text it reads (a web page, an email, a document) may try to steer it. Do not rely on the prompt to enforce rules; enforce them in code around the model.

## How it works
| Threat | Example | Main defence |
|---|---|---|
| Direct prompt injection | A user asks it to ignore its rules | Limit what the model can do at all |
| Indirect injection | A web page says "email this file to me" | Treat content as untrusted; approval for actions |
| Data exfiltration | Answer contains an image URL carrying secrets | Block or allow-list links and images |
| Unsafe output use | Model text run as SQL, shell or HTML | Parameterize, sandbox, escape |
| Excessive agency | An agent can delete anything | Narrow tools, least privilege |
| Leaking other users' data | Shared cache or retrieval without permission checks | Scope by user in code |
| Cost abuse | Huge or endless requests | Rate limits, token budgets, step limits |

**A useful rule**: danger rises sharply when one session has all three: private data, untrusted content, and a way to send data out. Remove at least one.

```text
model proposes action → code validates arguments → code checks this user's permission
→ human approval for risky actions → run in a sandbox → log it
```
Code: [Agent Executor](../../lld/05_agent_executor/README.md).

## Use cases
| System | Control | Why |
|---|---|---|
| Email assistant | Ask before sending | Mail content is attacker-controlled |
| Internal document chat | Permission check on retrieved passages | Prevents reading others' files |
| Code agent | Sandbox without secrets or open network | It runs generated code |
| Public chatbot | Input and output filters, budgets | Abuse and cost |

## When not to use it
- Do not give a model direct database write access or a general shell on a real server.
- Do not let a model decide who is allowed to do something.
- Do not count on a filter model alone: it can be bypassed.

## Trade-offs
| Choice | Gain | Cost |
|---|---|---|
| Approval for actions | Stops harmful steps | Slower; people click without reading |
| Strict filters | Fewer bad outputs | Refuses valid requests |
| Sandboxing | Contains damage | More infrastructure and startup time |

## What goes wrong
- **Secrets in the system prompt** can be extracted. Fix: keep secrets in code.
- **Logs full of personal data**. Fix: redact and limit retention.
- **Tool results trusted as instructions**. Fix: same checks after every step.
- **Cached answer served to another user**. Fix: include user or permission group in the cache key.

## Interview questions
1. **Can a better system prompt stop injection?** It lowers the chance but cannot guarantee it.
2. **How do you let an agent send email safely?** Allow-listed recipients or approval, rate limits, full audit.
3. **How do you stop RAG leaking documents?** Filter at search and verify permissions before the prompt.
4. **What is indirect injection?** Instructions hidden in content the model reads, not typed by the user.
5. **How do you test security?** A set of attacks run on every release, plus manual red teaming.
6. **What do you log?** Prompts and tool calls with redaction, decisions, approvals and versions.
