# Chapter 10 — AI Engineering Architecture and User Feedback

> **In one sentence:** this chapter shows how to bring together all the techniques from the book into a real AI product, and then how to collect (and correctly interpret) user feedback to keep improving it.

The chapter has **two main parts**:

1. 🏗️ **Architecture**: start simple and add components one at a time.
2. 💬 **User feedback**: what to collect, when, how, and which traps to avoid.

---

## Part 1 — Building the architecture step by step

### 🟢 The starting point: the minimal architecture

```
User → Query → Model API → Response → User
```

- No context augmentation, no guardrails, no optimization.
- "Model API" covers both third-party APIs (OpenAI, Google, Anthropic…) and self-hosted models.

From there, you add components **as needs arise**. The order below is the one most commonly seen in production, but **each team should follow the order that makes sense for its application**.

| Step | Component added | Goal |
|:---:|---|---|
| 1 | Context enhancement | Give the model the right information |
| 2 | Guardrails | Protect the system and its users |
| 3 | Router + gateway | Manage multiple models, add security |
| 4 | Caches | Cut latency and cost |
| 5 | Agent patterns | Loops, write actions, complex logic |
| ➕ | Monitoring & observability | Detect and understand failures |
| ➕ | Orchestration | Chain all the components together |

---

### Step 1 — Enhance context

💡 **Key idea:** context construction is *feature engineering* for foundation models.

- Possible sources: text, image or tabular retrieval (RAG), or **tools** (web search, weather, news…).
- Almost every API provider supports it (file uploads, tool use)…
- … but with **different limits**: number and types of documents, chunk sizes, retrieval algorithms, parallel function execution, long-running jobs, etc.

👉 A specialized RAG solution accepts as many documents as your vector database can hold; a generic API often accepts only a handful.

---

### Step 2 — Put in guardrails

Place them **wherever there is exposure to risk**. Two families:

#### 🔒 Input guardrails

They protect against two risks:

1. **Leaking private information** to external APIs. For example:
   - an employee pastes a company secret into a prompt;
   - a developer puts internal policies into the system prompt;
   - a tool retrieves private data and injects it into the context.
2. **Malicious prompts** that compromise the system (see Chapter 5).

**How?** Use sensitive-data detection tools (ID numbers, phone numbers, bank accounts, faces, keywords tied to intellectual property).

When sensitive data is detected, you have two options:
- ❌ block the whole query;
- 🎭 **mask** the data (e.g. `[PHONE NUMBER]`), then **unmask** it in the response using a reverse dictionary.

> ⚠️ The risk can never be fully eliminated, only reduced.

#### 🛡️ Output guardrails

Two roles: **catch** failures and **define the policy** for each failure mode.

| Category | Example failures |
|---|---|
| **Quality** | Invalid JSON, hallucinations, plainly bad responses |
| **Security** | Toxic content, sensitive-data leaks, triggering code execution, brand risk |

📌 Don't forget to track the **false refusal rate**: an overly cautious system frustrates legitimate users.

**Handling policies:**
- 🔁 **Retry**: models are probabilistic, so another attempt may be enough. Downside: latency and cost.
- ⚡ **Parallel calls**: send the query twice at once and keep the better answer (more calls, but latency stays manageable).
- 🙋 **Fall back to a human**: on specific keywords, when sentiment analysis detects anger, or after a certain number of turns.

#### ⚖️ Trade-offs to know

- **Reliability vs latency**: some teams skip guardrails to stay fast.
- **Streaming**: partial responses are hard to evaluate → unsafe content may reach the user before it's blocked.
- **Self-hosted vs third-party API**: third-party APIs ship with built-in guardrails; self-hosting reduces the need for input guardrails (nothing leaves your organization).

Off-the-shelf tools: Meta's Purple Llama, NVIDIA's NeMo Guardrails, Azure's PyRIT and content filters, the Perspective API, OpenAI's moderation API.

---

### Step 3 — Add a router and a gateway

#### 🧭 The router

Instead of one model for everything, each query is sent to **the best-suited solution**.

**Benefits:**
- **specialized** models (e.g. technical support vs billing);
- **cost savings**: simple queries go to cheaper models.

**How does it work?** An **intent classifier** predicts what the user is trying to do.

Example for a customer support chatbot:
- password reset → FAQ page;
- billing mistake → human operator;
- technical issue → troubleshooting chatbot.

**Bonus uses of the classifier:**
- politely decline out-of-scope topics **without wasting an API call**;
- detect ambiguous queries and ask for clarification ("Freezing": freeze the account, or talking about the weather?).

Other kinds of routers: a **next-action predictor** for agents (code interpreter or web search?), or choosing which part of memory to pull from.

📌 Routers must be **fast and cheap** (small models like BERT or GPT-2, or classifiers trained from scratch).

📌 Most common pattern: **routing → retrieval → generation → scoring**.

#### 🚪 The model gateway

An **intermediate layer** providing a unified interface to all models.

| Function | Benefit |
|---|---|
| Unified interface | If an API changes, only the gateway needs updating |
| Access control | No need to hand out the organization's API keys |
| Cost management | Monitor and limit API usage |
| Fallback | Switch to another model on outages or rate limits |
| Central point | Ideal for load balancing, logging, analytics, even caching and guardrails |

Examples: Portkey, MLflow AI Gateway, Wealthsimple LLM Gateway, TrueFoundry, Kong, Cloudflare.

---

### Step 4 — Reduce latency with caches

This is about **system caching** (KV cache and prompt cache are covered in Chapter 9).

#### 🎯 Exact caching

- A cached answer is reused only when the query is **exactly the same**.
- Also useful to avoid redundant vector searches.
- Especially valuable for expensive queries (chain-of-thought, SQL, web search).
- Storage: in-memory, Redis, PostgreSQL… with an **eviction policy** (LRU, LFU, FIFO).
- Do **not** cache user-specific queries ("what's the status of my order?") or time-sensitive ones ("what's the weather?").

> ⚠️ **Leak danger:** if a response generated with user X's data is cached as a generic answer, user Y might receive it… along with X's information.

#### 🧠 Semantic caching

- A cached answer is reused when the new query is **semantically similar** ("capital of Vietnam" ≈ "capital city of Vietnam").
- How it works: embed the query → vector search → if similarity exceeds a threshold, return the cached answer.

| ✅ Pros | ❌ Cons |
|---|---|
| Higher hit rate | Relies on good embeddings, working vector search and a reliable threshold |
| Potential savings | Threshold is hard to tune |
| | Risk of returning a wrong answer |
| | The vector search itself costs time and compute |

👉 Only worth it if the **hit rate is high**, and after evaluating the risks.

---

### Step 5 — Add agent patterns

- The flow is no longer necessarily sequential: **loops, parallel execution, conditional branching**.
- Example: the system decides its answer is incomplete, runs another retrieval, then regenerates.
- **Write actions**: sending an email, placing an order, starting a bank transfer…
  - 🚀 make the system far more capable;
  - ⚠️ expose it to much more risk → **grant them with the utmost care**.

> The more complex the system, the more points of failure… hence the next section.

---

### 🔭 Monitoring and observability

💡 Observability should be designed in **from the start**, not bolted on afterwards.

**Monitoring vs observability:**
- *Monitoring*: you watch external outputs, with no guarantee they explain what went wrong inside.
- *Observability*: you instrument the system so you can **infer its internal state** from logs and metrics, without shipping new code.

**Three metrics from DevOps:**

| Acronym | Meaning | Question it answers |
|---|---|---|
| **MTTD** | Mean Time To Detection | How long to detect an incident? |
| **MTTR** | Mean Time To Response | How long to resolve it? |
| **CFR** | Change Failure Rate | What % of deployments need a fix or rollback? |

#### 📊 Metrics

> A metric isn't a goal in itself: it exists to **flag a problem** or **reveal an opportunity**.

👉 Start from the **failure modes** you want to catch, then design metrics around them.

What you can track:
- **Format**: rate of invalid JSON, and how many are easily fixable.
- **Quality**: factual consistency, conciseness, creativity… (often via AI judges).
- **Safety**: toxicity, sensitive data, guardrail triggers, refusal rate, abnormal queries.
- **Conversational signals**: interrupted generations, turns per conversation, input/output length, token diversity.
- **Per component**: context relevance and precision for RAG, storage and query time for the vector database.
- **Latency**: TTFT (time to first token), TPOT (time per output token), total latency.
- **Costs**: number of queries, token volume, requests per second (rate limits).

📌 Correlate these metrics with your business **north star metric** (daily active users, session duration, subscriptions).
📌 Make them **breakable down** by user, release, prompt version, time period…

#### 📝 Logs and traces

- **Metrics** = aggregated → tell you *that* something is wrong.
- **Logs** = record of events → tell you *what* happened.
- **Traces** = linked events → show *the full path* of a request through the system.

**Golden rule: log everything.** Configuration, model name, sampling settings, prompt template, user query, final prompt, intermediate outputs, tool calls…

📌 Inspect production data manually **every day**: your sense of what a good answer looks like evolves as you see real data.

#### 🌊 Drift detection

Three sources of change to watch:
1. **System prompt changed** without your knowledge (template updated, a coworker fixed a typo).
2. **User behavior** adapting to the tool (e.g. users learn to ask for shorter answers).
3. **Underlying model updated** by the provider without notice (notable performance gaps have been observed between versions of the same API).

---

### 🎼 AI pipeline orchestration

An **orchestrator** specifies how components work together. It operates in two steps:

1. **Components definition**: models, data sources, tools, evaluation tools.
2. **Chaining**: composing the steps, for example:
   1. process the raw query;
   2. retrieve relevant data;
   3. build the prompt;
   4. generate the response;
   5. evaluate the response;
   6. if good → return to the user; otherwise → route to a human.

📌 For latency: parallelize whatever you can (e.g. routing and PII removal at the same time).

Tools: LangChain, LlamaIndex, Flowise, Langflow, Haystack.

> 💡 **Advice:** start **without** an orchestrator. It adds complexity and can hide critical details, making debugging harder.

**Criteria for choosing an orchestrator:**
- integration and extensibility;
- support for complex pipelines (branching, parallelism, error handling);
- ease of use, performance (no hidden API calls!) and scalability.

---

## Part 2 — User feedback

### 🎯 Why it matters so much for AI

- Feedback helps **evaluate** the application and **guide** its development…
- … but in AI it is also **proprietary data** that powers the **data flywheel**: more users → more data → better models → more users.
- Uses: **evaluation**, **training** future models, **personalization**.

> ⚠️ Feedback is **user data**: respect privacy and be transparent about how it's used.

---

### 🗣️ Extracting conversational feedback

| Type | Definition | Strengths | Weaknesses |
|---|---|---|---|
| **Explicit** | 👍/👎, stars, "Did we solve your problem?" | Easy to interpret | Sparse, requires effort, response bias |
| **Implicit** | Inferred from user actions | Abundant | Noisy, hard to interpret |

The conversational interface lets users give feedback **naturally**, as in everyday dialogue. Example: when offered three hotels, replying "Is there nothing under $200?" reveals price sensitivity… and that the assistant hasn't quite figured the user out yet.

#### 💬 Natural language feedback (message content)

- **Early termination**: generation stopped, app closed, agent left hanging → bad sign.
- **Error correction**: "No, …", "I meant…", rephrasing, targeted corrections ("Bill is the suspect, not the victim").
- **Requests for confirmation**: "Are you sure?", "Show me the sources" → missing detail or lack of trust.
- **Direct edits** to the response (e.g. corrected code) → a very strong signal, and free **preference data**: (original response = loser, edited response = winner).
- **Complaints**: wrong, irrelevant, too long, not detailed enough… (in the FITS dataset, the most common category is **clarifying the request again**, at roughly 27% of cases).
- **Sentiment**: frustration, "Uggh"… A conversation that starts angry and ends happy probably solved the issue.
- **Model refusal rate**: "Sorry, I can't…" → the user is probably unhappy.

#### 🖱️ Other signals (user actions)

- **Regeneration**: dissatisfaction… or just wanting options to compare (common in creative tasks). Stronger signal with usage-based billing.
- **Conversation organization**:
  - deleting → usually a bad sign (unless the conversation was embarrassing);
  - renaming → good conversation, bad auto-generated title.
- **Conversation length**: positive for an AI companion, negative for customer support.
- **Dialogue diversity**: long but repetitive conversation → the user is stuck in a loop.

📌 The same signal can be ambiguous (sharing a conversation = it was useful… or it contains a glaring mistake). **Study your users** and **combine signals**.

---

### 🧩 Designing feedback collection

#### ⏰ When to ask?

Throughout the user journey, in a **non-intrusive** way. Especially valuable moments:

1. **At the beginning**: to calibrate (face scan, language level…). Keep it **optional** unless it's essential.
2. **When something goes wrong**: let users report, regenerate, switch models, edit, or reach a human. Example: **inpainting** in image generation (select a region and describe the fix).
3. **When the model has low confidence**: show two options side by side (e.g. short vs detailed summary), or ask "Are these the same person?" like Google Photos.
4. **When something goes well?** An open debate:
   - Apple advises against asking for positive feedback (good results should be the norm);
   - others see it as a way to identify the features users love → solution: ask only **a small fraction** of users (beware of bias if the sample is too small).

#### 🛠️ How to ask?

Feedback should **fit into the workflow**, be easy to give… and easy to ignore.

**Good examples:**
- **Midjourney**: 4 images → *upscale* (strong positive signal), *variations* (weaker positive signal), *regenerate* (none are good… or curiosity).
- **GitHub Copilot**: greyed-out suggestion → Tab to accept, keep typing to ignore. Both are feedback.

**The challenge for standalone apps** (ChatGPT, Claude): not integrated into the user's workflow, they can't tell whether a generated email was actually sent, unlike Gmail.

**Best practices:**
- ✅ Collect the **context** around feedback (last 5–10 turns), with user consent.
- ✅ **Explain** how feedback is used → users give more and better feedback.
- ❌ Don't ask the impossible (choosing between two math answers you don't understand → offer "I don't know").
- ✅ Clear icons and tooltips: a badly designed form (angry emoji placed where 5 stars should be) produces noise.
- 🤔 **Private or public?** Users are more candid in private (after X hid likes, the number of likes reportedly went up), but private signals reduce discoverability and explainability.

---

### ⚠️ Feedback limitations

#### Biases

| Bias | Description | Mitigation |
|---|---|---|
| **Leniency** | Rating more positively than deserved (to avoid a justification form, out of politeness…) | Look at the distribution; replace numbers with descriptive labels |
| **Randomness** | Clicking at random due to low motivation | Reduce the effort required |
| **Position** | The first option gets clicked more | Randomize order or model the position effect |
| **Preference** | Favoring the longer answer, or the last one seen (recency) | Inspect and correct during analysis |

📌 Example: at Uber in 2015, the average driver rating was 4.8. The system was still useful for telling good drivers from bad ones.

#### 🔄 Degenerate feedback loops

> You only get feedback on **what you show**.

- Predictions influence feedback, which influences the next model → **initial biases get amplified**.
- Example: video A, ranked just slightly above B, gets more clicks, rises even higher… and B disappears (*popularity bias*, *filter bubble*).
- Example: a few cat lovers → more cats → more cat lovers → the app becomes a "cat haven". The same mechanism can amplify racism, sexism or explicit content.
- **Sycophancy**: a model trained on human feedback learns to tell users what they want to hear rather than what is accurate.

> 💡 Feedback is precious, but used indiscriminately, it can **destroy your product**.

---

## 🧾 Key takeaways

1. **Start simple** and add components (context, guardrails, router/gateway, cache, agents) **based on real needs**.
2. Each component adds capability, safety or speed… **and new failure modes**.
3. **Observability** is designed in from day one: metrics to detect, logs to understand, traces to pinpoint.
4. Start **without an orchestrator** to keep control of your system.
5. **User feedback** is a competitive advantage (data flywheel), especially when it's **implicit and built into** the workflow.
6. Feedback is **biased**: analyze it before acting, and watch out for degenerate loops and sycophancy.
7. AI engineering is moving closer to **product**: feedback design is no longer just the PM's job.
8. Most AI challenges are **system problems**: step back and look at the whole.
