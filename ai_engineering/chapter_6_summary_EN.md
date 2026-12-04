# Chapter 6 — RAG and Agents

*A study-friendly summary*

---

## 🧭 Before we start: what is this chapter about?

To answer well, a model needs two things:

1. **instructions**: *how* to do the task (Chapter 5);
2. **context**: *the information* needed to do it.

Instructions are **the same for every query**. Context **changes with each query**.

> 💡 **Key idea**
> A person missing information is more likely to get things wrong. So is a model: without context, it **hallucinates**.

This chapter covers the two main ways to build that context:

| Pattern | Principle |
|---|---|
| **RAG** | The model **retrieves** information from external sources (documents, databases). |
| **Agents** | The model **uses tools** (web search, APIs, code…) and can even **act** on the world. |

It ends with a third topic that ties both together: **memory**.

---

# Part 1 — RAG

## 1.1 What is RAG?

**RAG** stands for *Retrieval-Augmented Generation*: generation enhanced by retrieving information.

> 📖 **Definition**
> RAG improves a model's response by **retrieving relevant information** from an external memory: an internal database, past chat sessions, the internet…

**A bit of history:**
- **2017**: Chen et al. introduce the "retrieve then generate" pattern. The system fetches the 5 most relevant Wikipedia pages, then a model "reads" them to answer.
- **2020**: Lewis et al. coin the term *RAG*. They show that with the right information, the model gives **more detailed** answers and **hallucinates less**.

**Concrete example**
> *"Can Acme's fancy-printer-A300 print 100 pages per second?"*
> The model will answer much better if it's given the A300's **spec sheet**.

### 🔁 A useful analogy

> Building context for a foundation model is the equivalent of **feature engineering** in classical ML.
> In both cases, you give the model **the information it needs** to process the input.

---

## 1.2 Will long context windows kill RAG?

Many people think so. The author doesn't, and she gives **two arguments**:

**① Data grows faster than context windows.**
People keep creating data and rarely delete it. Some applications will always need more than a model's limit.

**② Being able to read long context doesn't mean using it well.**
The longer the context, the more likely the model is to **focus on the wrong part**. And every extra token costs money and time.

> ✅ **What RAG brings**: sending the model only the **most relevant** information. Fewer tokens, and often better answers.

> 📝 **Note**: Anthropic says that for Claude, if your knowledge base is **under 200,000 tokens** (about 500 pages), you can put all of it in the prompt, no RAG needed.

---

## 1.3 RAG architecture

A RAG system has **two components**:

```
            ┌──────────────┐        ┌──────────────┐
  Query ───▶│  RETRIEVER   │──────▶ │  GENERATOR   │──▶ Answer
            │   (search)   │ docs   │   (model)    │
            └──────┬───────┘        └──────────────┘
                   │
            External memory
          (docs, database, web)
```

- **The retriever** fetches information.
- **The generator** produces the answer from that information.

> ⚠️ **The key point**: a RAG system is **only as good as its retriever**.

### The retriever's two functions

| Function | Role |
|---|---|
| **Indexing** | Processing data so it can be retrieved quickly later. |
| **Querying** | Sending a query to fetch the relevant data. |

👉 How you **index** depends on how you want to **retrieve**.

### Chunking

A document can be 10 tokens… or 1 million. Retrieving whole documents can blow up your context.

**Solution**: split each document into **chunks** of manageable size. For each query, fetch the most relevant chunks, add them to the prompt, and send everything to the model.

---

## 1.4 Retrieval algorithms

Information retrieval is nothing new: the idea is **a century old**. It powers search engines and recommender systems.

> 🎯 **Core principle**: rank documents by their **relevance** to the query.
> Algorithms differ in **how they compute** that relevance score.

Two main families:

| Family | Also called | What it compares |
|---|---|---|
| **Term-based** | Lexical retrieval | **Words** |
| **Embedding-based** | Semantic retrieval | **Meaning** |

> 📝 You'll also see **sparse** (mostly-zero vectors) vs. **dense** in the literature. The author prefers term-based vs. embedding-based, which is clearer. For example, SPLADE uses sparse embeddings but behaves like semantic retrieval.

---

### 🔤 A. Term-based retrieval

**The idea**: find documents that contain the query's words.

This raises **two problems**, each with its fix:

**Problem 1: too many documents contain the word.**
→ Keep those that contain it **most often**.
→ That's **Term Frequency (TF)**.

**Problem 2: not all words matter equally.**
In *"easy-to-follow recipes for Vietnamese food to cook at home"*, "Vietnamese" and "recipes" matter more than "for" or "at".
→ Intuition: **the more documents a word appears in, the less informative it is.**
→ That's **Inverse Document Frequency (IDF)**: total number of documents divided by the number of documents containing the word.

> 🧮 **IDF example**: 10 documents, 5 contain the word → IDF = 10 / 5 = **2**.
> The higher the IDF, the more important the word.

**TF-IDF** combines both measures.

#### Classic tools

- **Elasticsearch** (built on Lucene): uses an **inverted index**, a dictionary mapping each word to the documents that contain it.

  | Term | Doc count | (doc, frequency) |
  |---|---|---|
  | banana | 2 | (10, 3), (5, 2) |
  | machine | 4 | (1, 5), (10, 1), (38, 9), (42, 5) |

- **BM25**: an improvement on TF-IDF that **normalizes by document length** (long documents naturally contain more words). It remains **a very strong baseline**, hard to beat.

#### The tokenization trap

Splitting a query into words can **break meaning**: "hot dog" becomes "hot" + "dog".
→ Fix: treat **common n-grams** as single terms.
→ Usually also: lowercasing, removing punctuation and stop words ("the", "and", "is"…).

---

### 🧠 B. Embedding-based (semantic) retrieval

**The problem with term-based retrieval**: it compares **words**, not **meaning**.

> 🎬 **Example**: searching "transformer architecture" may return documents about… electrical transformers or the *Transformers* movie!

**The fix**: compare **meaning** using **embeddings**, vectors that represent what a text means.

#### How it works

**At indexing**: each chunk is converted into an embedding and stored in a **vector database**.

**At query time**:
1. Convert the query into an embedding **with the same model**.
2. Fetch the **k chunks** whose embeddings are **closest**.

> ⚠️ If the embedding model is bad, the whole retrieval is bad.

#### Vector search

Storing vectors is easy. The hard part is **quickly finding nearby vectors**.

**The naive method: k-NN (k-nearest neighbors)**
1. Compute similarity (e.g., cosine) between the query and **every** vector.
2. Rank them.
3. Keep the top k.

✅ Precise. ❌ Slow: only for small datasets.

**For large datasets: ANN (Approximate Nearest Neighbors)**
Trade a little accuracy for a lot of speed.

| Algorithm | One-sentence idea |
|---|---|
| **LSH** | Hash similar vectors into the same "buckets". |
| **HNSW** | Build a **multi-layer graph** and walk from neighbor to neighbor. |
| **Product Quantization** | **Compress** each vector into subvectors to compute faster. |
| **IVF** | Group vectors into **clusters** (K-means) and only search the closest ones. |
| **Annoy** (Spotify) | Build several random **binary trees** and traverse them. |

Common libraries: **FAISS** (Meta), **ScaNN** (Google), **Annoy** (Spotify), **Hnswlib**.

> 📝 Any database that can store vectors can become a "vector database". Many traditional databases are adding support.

---

### ⚖️ C. Term-based or embedding-based: how to choose?

| | 🔤 Term-based | 🧠 Embedding-based |
|---|---|---|
| **Speed** | Much faster | Query embedding + vector search: slower |
| **Performance** | Strong out of the box, but hard to improve. Can fail on ambiguous words | Can beat term-based retrieval with finetuning. Handles more natural queries |
| **Cost** | Much cheaper | Embeddings, storage and search can be expensive |

> ⚠️ **Embedding weakness**: they can **bury exact keywords**, like an error code (`EADDRNOTAVAIL (99)`) or a product name.

> 💸 **Order of magnitude**: vector database spending can reach **one-fifth or even half** of a company's model API spending.

---

### 📏 D. Evaluating a retriever

Two main metrics:

| Metric | Question |
|---|---|
| **Context precision** | Of the retrieved documents, how many are **relevant**? |
| **Context recall** | Of the relevant documents, how many were **retrieved**? |

> 💡 **Precision** is easier to compute in production: an AI judge is enough. **Recall** requires annotating **every** document in the database for each query.

If **order** matters, use **NDCG**, **MAP** or **MRR**.

**For semantic retrieval, also evaluate:**
- embedding quality (the **MTEB** benchmark);
- the indexing vs. querying trade-off (the **ANN-Benchmarks** site: recall, queries per second, build time, index size);
- a detailed index like **HNSW** is accurate and fast to query but slow and memory-hungry to build. **LSH** is the opposite.

The **BEIR** harness covers 14 retrieval benchmarks.

> ✅ **In short, a RAG system is evaluated at three levels:**
> 1. retrieval quality;
> 2. final answer quality;
> 3. embedding quality (for semantic retrieval).

---

### 🤝 E. Combining approaches: hybrid search

In production, both families are often combined. That's **hybrid search**.

**Option 1 — In sequence (reranking)**
1. A **fast, less precise** retriever (term-based) fetches candidates.
2. A **precise but costly** mechanism (vectors) picks the best ones.

> 🎬 Example: fetch every document containing "transformer", then use vector search to keep those actually about the neural network architecture.

**Option 2 — In parallel (ensemble)**
Several retrievers each produce a ranking, and the rankings are **merged**.

The classic algorithm is **RRF (Reciprocal Rank Fusion)**:
- a document ranked 1st gets 1/1 = **1** point;
- ranked 2nd, it gets 1/2 = **0.5** points;
- points from all retrievers are **added up**.

> 🧮 Ranked 1st by one retriever and 2nd by another → 1 + 0.5 = **1.5**.
> (The real formula adds a constant *k*, often 60.)

---

## 1.5 Optimizing retrieval: 4 levers

### ✂️ Lever 1 — Chunking strategy

**Chunking options:**
- **Fixed size**: by characters, words, sentences or paragraphs (e.g., 2,048 characters).
- **Recursive**: section → paragraph → sentence, until it fits. This avoids splitting related passages.
- **Specialized**: by programming language, by Q&A pair, by language…
- **By tokens** (using the model's tokenizer): convenient, but you must **reindex everything** if you change models.

**Overlap**

> 📝 *"I left my wife a note"* split into *"I left my wife"* + *"a note"*: the meaning is lost.
> A small overlap (e.g., 20 characters for 2,048) ensures boundary information ends up in at least one chunk.

**The size dilemma**

| Smaller chunks ➕ | Smaller chunks ➖ |
|---|---|
| More chunks fit in the context | Information loss (the topic is only mentioned in one piece) |
| More diverse information | Twice as many embeddings to generate and store, slower search |

> ⚠️ **There's no universal best size.** You have to experiment.

### 🔃 Lever 2 — Reranking

It reorders results to make them more accurate. It's useful to **reduce the number of documents** sent to the model.

- With a more precise model (see hybrid search).
- By **date**, to favor recent information (news, email, stock analysis).

> 💡 **Difference from a search engine**: in a search engine, 1st vs. 5th changes everything. In a context, what matters is **being included**. Order matters a bit (models read the start and end better), but less.

### ✏️ Lever 3 — Query rewriting

> **User**: When did John Doe last buy something from us?
> **AI**: Two weeks ago, a Fruity Fedora hat.
> **User**: How about Emily Doe?

*"How about Emily Doe?"* means nothing on its own. Rewrite it as:
→ *"When did Emily Doe last buy something from us?"*

This can be done with an AI model and a prompt like *"Rewrite the last question so it makes sense on its own"*.

> ⚠️ For *"How about his wife?"*, you first need to **know who his wife is**. If the information is missing, the model should **say so**, not invent a name.

### 🏷️ Lever 4 — Contextual retrieval

**The idea**: **enrich each chunk** so it's easier to find.

- Add **metadata**: tags, keywords, entities, error codes (which fixes the buried-keyword problem of embeddings).
- Add the **questions** the chunk answers (*"I forgot my password"*, *"I can't log in"*…).
- Add **context from the original document**.

> 🧪 **Anthropic's method**: a model generates, for each chunk, a short **50–100 token** context that situates it in the full document. This context is **prepended to the chunk**, then everything is indexed.

---

## 1.6 Choosing a retrieval solution: the checklist

- ☐ Which mechanisms are supported? **Hybrid search**?
- ☐ For a vector database: which embedding models and algorithms?
- ☐ **Scalability**: data volume and query traffic?
- ☐ **Indexing** time? Bulk operations?
- ☐ Query **latency**?
- ☐ **Pricing**: by document volume or by query volume?

(Plus enterprise needs: access control, compliance…)

---

## 1.7 RAG beyond text

### 🖼️ Multimodal RAG

Context can include **images, video, audio**…

> Question: *"What color is the house in the movie Up?"*
> The retriever can return **a picture** of the house.

Two approaches:
- via **metadata** (title, caption);
- via **content**, with a multimodal embedding model like **CLIP**, which puts text and images in the same vector space.

### 📊 RAG with tabular data

> Fictional store **Kitty Vogue** (cat fashion):
> *"How many Fruity Fedoras were sold in the last 7 days?"*

The workflow is different:

```
Question ──▶ ① Text-to-SQL ──▶ ② Run SQL ──▶ ③ Generate ──▶ Answer
```

1. **Text-to-SQL**: translate the question into a SQL query using the table schemas.
2. **Execute** the query.
3. **Generate** the answer from the result.

> 💡 If there are too many tables to fit in context, add a step that **predicts which tables to use**.

---

# Part 2 — Agents

## 2.1 What is an agent?

> 📖 **Definition** (Russell & Norvig)
> An agent is **anything that can perceive its environment and act upon it**.

So an agent is defined by **two things**:

| Element | Examples |
|---|---|
| 🌍 **Its environment** | A game (Minecraft, Go), the internet, a kitchen, the road system, a computer… |
| 🛠️ **Its possible actions** | Defined by the **tools** it can access |

The two are linked: the environment **determines** which tools are possible (in chess, only legal moves exist), and the tools **limit** the environment (a robot that can only swim stays in water).

> 💡 **You already use agents!**
> - **ChatGPT** is an agent: web search, Python execution, image generation.
> - **A RAG system** is an agent: the retriever and SQL executor are its tools.
> - **SWE-agent**: its environment is the computer, its actions are navigating, searching, viewing and editing files.

### The AI's role in the agent

The AI is **the agent's brain**. It:
1. receives the task and feedback from the environment;
2. **plans** a sequence of actions;
3. decides when the task is **done**.

**Example: project Fruity Fedora sales over 3 months**

```
💭 Reasons: I need sales data from the last 5 years
🛠️ Generates the SQL query  →  🛠️ Runs it
💭 Reasons: not enough data, I also need past marketing campaigns
🛠️ Generates the SQL query  →  🛠️ Runs it
💭 Reasons: that's enough → produces the projection
✅ Reasons: task complete
```

### Why agents need stronger models

**① Mistakes compound.**

> 🧮 With **95%** accuracy per step:
> - over **10** steps: about **60%** overall;
> - over **100** steps: **0.6%**!

**② The stakes are higher.** With tools, an agent can do impactful things, and therefore make **serious mistakes**.

---

## 2.2 Tools

Without tools, a model can do **one thing** (generate text, or images). Tools make it **far more capable**.

There are two kinds of actions:
- 👁️ **read**: perceiving the environment;
- ✍️ **write**: acting on the environment.

The set of tools an agent has is its **tool inventory**.

Three categories of tools:

### 📚 Category 1 — Knowledge augmentation

This is context construction: text or image retrievers, SQL executors, internal people search, inventory APIs, Slack search, email readers…

**Web browsing** deserves a special mention: it keeps the model from going **stale** (weather, news, stock prices, flight status…).

> ⚠️ But it also opens the door to the **worst corners of the internet**. Choose your APIs carefully.

### 🚀 Category 2 — Capability extension

These tools **compensate for the model's weaknesses**:

| Weakness | Tool |
|---|---|
| Bad at math (199,999 ÷ 292?) | 🧮 Calculator |
| Dates and time zones | 📅 Calendar, converter |
| Weak languages | 🌐 Translator |
| Running and testing code | 💻 Code interpreter |

> 💡 **More efficient than training**: rather than teaching the model arithmetic, give it a calculator.

Tools can also make a model **multimodal**: ChatGPT generates images through **DALL-E**, and a text model can read PDFs via **OCR** or audio via **transcription**.

> 📈 **Chameleon**: GPT-4 with **13 tools** beats GPT-4 alone (**+11.37%** on ScienceQA, **+17%** on TabMWP).

> ⚠️ Automatic code execution exposes you to **code injection** (see Chapter 5).

### ✍️ Category 3 — Write actions

The agent **changes** the world: deleting a SQL table, replying to an email, starting a bank transfer…

This lets you automate **a whole workflow**, such as customer outreach: researching leads, finding contacts, drafting and sending emails, following up, recording orders.

> ⚠️ **The intern analogy**
> You wouldn't give an intern permission to delete your production database. Don't let an unreliable AI start bank transfers either.

The author stays optimistic: if we can trust a machine to take us to space, we may one day trust well-secured agents. And humans make mistakes too.

> 📝 Most providers call tool use **function calling**.

---

## 2.3 Planning

### What is a task?

> A task = **a goal** + **constraints**.
> 🧳 *Plan a two-week trip from San Francisco to India* (goal) *with a $5,000 budget* (constraint).

A **plan** is the roadmap of steps to follow.

### Not all plans are equal

> ❓ *"How many companies without revenue have raised at least $1 billion?"*
>
> - **Option A**: find all companies without revenue, then filter by amount raised.
> - **Option B**: find those that raised $1B, then filter by revenue. ✅
>
> Option B is far more efficient: there are many fewer companies that raised $1B than companies without revenue.

### 🔑 Key principle: decouple planning from execution

**The risk**: an agent that directly executes an absurd 1,000-step plan can run **for hours** and burn through your API budget.

**The fix**: **generate** a plan, **validate** it, and only then **execute** it.

```
  ┌──────────┐     ┌──────────┐     ┌──────────┐
  │ GENERATE │────▶│ VALIDATE │────▶│ EXECUTE  │
  │   plan   │     │   plan   │     │   plan   │
  └──────────┘     └────┬─────┘     └────┬─────┘
       ▲                │ ❌ bad          │
       └────────────────┘                │
       ▲                                 │
       └───── evaluate the outcomes ◀────┘
```

**How do you validate a plan?**
- With **heuristics**: reject non-existent tools, plans longer than X steps.
- With an **AI judge**.

> 💡 With three components (generate, validate, execute), you already have a **multi-agent system**. In fact, most agents are.

**To go faster**: generate **several plans in parallel** and keep the best one (at extra cost).

### Understanding intent

An **intent classifier** helps pick the right tools:
- billing question → recent payments tool;
- forgotten password → documentation search;
- out of scope → classify as **IRRELEVANT** and decline politely.

### Human in the loop

A human can step in **at any stage**:
- providing a high-level plan;
- validating a plan;
- **approving** risky operations (updating a database, merging code).

> ✅ Clearly define **the level of automation allowed for each action**.

### 🔄 The full cycle

1. **Generate the plan** (task decomposition)
2. **Reflect**: is the plan good? If not, generate another.
3. **Execute** (function calls)
4. **Reflect**: is the goal met? Fix mistakes, replan if needed.

> 💡 You already know these building blocks: *"think step by step"* = decomposition, *"check your answer"* = reflection.

---

### 🤔 Can LLMs really plan?

This is **an open question**.

**The skeptics:**
- **Yann LeCun**: autoregressive LLMs **can't** plan.
- **Kambhampati**: LLMs are good at **extracting general knowledge** about planning, not at producing **executable plans**.

**The author's nuanced view:**

> Planning means **searching** among paths, **predicting** each one's outcome, and picking the best. It sometimes requires **backtracking**.

- The argument "an autoregressive model can't backtrack" is debatable: it can **revise** its path or **start over**.
- It may simply lack the **right tools**: to plan, you need to know not just the possible actions but their **consequences** (does turning right mean falling off the cliff?).
- An LLM holds a lot of knowledge about the world and could act as a **world model** to predict those consequences (Hao et al., 2023).
- And even if it can't plan alone, it can be **part of** a planner, with a search tool and state tracking.

> 📝 **FM agent vs. RL agent**: same structure (environment + actions). The difference is the planner: trained by **reinforcement learning** (slow, costly) on one side, **the model itself** (prompted or finetuned) on the other. The two will likely merge eventually.

---

### 🛠️ Generating plans in practice

**The simplest way: prompt engineering.**

List the available actions and give examples:

```
Task: "Tell me about Fruity Fedora"
Plan: [fetch_product_info, generate_query, generate_response]
```

**The parameter problem**: parameters are often inferred from previous steps. If `get_time()` returns *2030-09-13*, the agent deduces the "last week" date range.

> ⚠️ But information is often missing: *"Average price of best-selling products"*: how many products? Over what period? The model has to **guess**, and it can be wrong or **hallucinate** a function or parameter.

**5 levers for better planning:**
1. ✍️ A better system prompt with more examples
2. 📖 Better descriptions of tools and their parameters
3. 🔧 Simpler functions (split a complex function into two)
4. 💪 A stronger model
5. 🎯 A model finetuned for planning

### 📞 Function calling

**How it generally works:**
1. **Declare the tool inventory**: function name, parameters, documentation.
2. **Specify allowed tools** per query, with a mode:
   - `required`: must use at least one tool;
   - `none`: no tools;
   - `auto`: the model decides.

> 🧪 *"How many kilograms are 40 pounds?"* → the model responds: call `lbs_to_kg` with `{"lbs": 40}`.

> 💡 **Tip**: always ask the agent to **report the parameters** it uses, and check them.

### 🔭 Planning granularity

> There's a trade-off: a **detailed** plan is hard to generate but easy to execute. A **high-level** plan is the opposite.

**Solution: plan hierarchically** (quarters → months → weeks).

**Function names or natural language?**

| Plan with function names | Plan in natural language |
|---|---|
| `get_time()`, `fetch_top_products()`… | "get current date", "find best-selling product"… |
| ❌ Breaks if a tool is renamed | ✅ Robust to API changes |
| ❌ Retrain if you finetuned | ✅ The model hallucinates less |
| ✅ Directly executable | ❌ Needs a **translator** to commands (a simple task a small model can handle) |

### 🔀 Complex plans (control flows)

| Flow | Example |
|---|---|
| **Sequential** | Run the SQL *after* generating it |
| **Parallel** | Fetch the price of 100 products at the same time |
| **If statement** | Read NVIDIA's earnings report, then buy *or* sell |
| **For loop** | Generate random numbers *until* you get a prime |

> 💡 Here, **the AI** decides the conditions, not deterministic code. When choosing a framework, check which flows it supports: **parallelism** cuts latency a lot.

---

### 🪞 Reflection and error correction

> Reflection isn't **required** for an agent to work, but it is for an agent to **succeed**.

**When to reflect?**
- after the query: is it feasible?
- after planning: does the plan make sense?
- after each step: are we on track?
- at the end: is the task done?

**ReAct** (Yao et al., 2022): interleave **reasoning** and **action**.

```
Thought 1     : ...
Act 1         : ...
Observation 1 : ...
   ... (until the task is done) ...
Thought N     : ...
Act N         : Finish [answer]
```

**Reflexion** (Shinn et al., 2023) splits reflection into two modules:
- an **evaluator** that judges the outcome;
- a **self-reflection** module that analyzes what went wrong.

> 🧪 Example: generated code fails 1/3 of the tests. The agent realizes it forgot all-negative arrays and generates a new version that handles them.

| ✅ Pros | ❌ Cons |
|---|---|
| Easy to implement | Lots of tokens (thoughts, observations) |
| Surprisingly good performance gains | Higher cost and latency |
| | Many examples in the prompt, so less room for everything else |

---

### 🧰 Choosing tools

> More tools = more capabilities… but also **harder** to use well (and descriptions that take up context space).

Inventory sizes vary a lot: **Toolformer** (5 tools), **Chameleon** (13), **Gorilla** (1,645 APIs!).

**4 ways to decide:**
1. Compare performance with **different tool sets**.
2. Run an **ablation**: remove a tool. If nothing changes, drop it.
3. Spot the tools the agent **often gets wrong** and replace them if they stay too hard despite prompting or finetuning.
4. Plot the **distribution of tool calls**.

**What we observe (Chameleon):**
- different **tasks** need different tools (ScienceQA relies heavily on knowledge retrieval);
- different **models** have different **preferences** (GPT-4 uses a wider set of tools than ChatGPT).

**What if the agent built its own tools?**
- **Chameleon** studies **tool transitions**: if two tools are often used together, they can be merged into one.
- **Voyager** uses a **skill manager**: each new skill (a program) that works is added to a reusable library.

---

## 2.4 Agent failure modes and evaluation

> 🎯 **Evaluation means detecting failures.**
> Method: identify the **failure modes** and measure how **often** each happens.

### ❌ Planning failures

**1. Tool use errors (the most common case)**

| Error type | Example |
|---|---|
| Invalid tool | Calling `bing_search`, which isn't in the inventory |
| Valid tool, invalid parameters | `lbs_to_kg` called with 2 parameters instead of 1 |
| Valid tool, wrong values | `lbs = 100` instead of `120` |

**2. Goal failure**
> 🧳 Trip San Francisco → **Hanoi**, $5,000: the agent plans a trip to **Ho Chi Minh City**, or blows the budget.

> ⏰ **An often-forgotten constraint: time.** A grant proposal finished after the deadline is useless.

**3. Reflection error**
> 🏨 Assign 50 people to 30 rooms: the agent places 40 and **insists** it's done.

**How to measure?** Build a test set of (task, tool inventory), generate K plans per task, and compute:
- % of valid plans;
- average number of attempts to get a valid plan;
- % of valid tool calls;
- frequency of each error type.

Then analyze: **which task types** fail? **Which tools** cause trouble?

### 🔧 Tool failures

The right tool is called, but **the output is wrong**:
- the tool itself is wrong (bad image caption, incorrect SQL);
- the plan was **translated** into commands incorrectly;
- a **tool is missing** (no internet access to get a stock price).

> ✅ **Good practices**: test each tool **independently**, **log** every call and its output, and watch domain experts work to learn which tools are **missing**.

### 🐢 Efficiency

An agent can succeed… inefficiently. Track:
- average number of **steps** per task;
- average **cost** per task;
- **duration** of each action (which ones are slow or expensive?).

> 💡 **Careful when comparing to humans**: visiting 100 web pages is slow for a human, trivial for an agent that opens them all at once.

---

# Part 3 — Memory

## 3.1 Why memory?

RAG and agents handle **a lot of information**, often more than the context limit. An agent has to keep track of instructions, examples, plans, tool outputs, reflections…

## 3.2 The three types of memory

| Memory | Where? | Characteristics | 🧍 Human equivalent |
|---|---|---|---|
| **Internal knowledge** | In the model's weights | Available everywhere, changes only through retraining | Knowing how to breathe |
| **Short-term memory** | The context | Fast but **limited**, doesn't persist across tasks | The name of someone you just met |
| **Long-term memory** | External sources (RAG) | Persistent, editable **without touching the model** | Books, notes, computers |

> 🎯 **Which memory for which information?**
> - needed for **every** task → **internal knowledge** (training or finetuning);
> - needed **rarely** → **long-term memory**;
> - needed **right now** → **short-term memory**.

## 3.3 What memory brings

1. **Handling information overflow** within a session.
2. **Persisting information across sessions**. An AI coach you have to tell your life story every time is useless. If it remembers you loved *The Three-Body Problem*, it can suggest similar books.
3. **Staying consistent**: remembering previous answers, so the same joke gets the same rating twice.
4. **Preserving data structure**: storing leads in a spreadsheet, a list of actions in a queue…

## 3.4 How to manage memory

A memory system has two functions:
- **management**: what goes in short-term memory, what goes to long-term memory;
- **retrieval**: finding useful information in long-term memory (like RAG).

> 💡 **Splitting the context**: if 30% of the context is reserved for information retrieved from long-term memory, short-term memory gets 70%. Beyond that, the overflow moves to long-term memory.

**Management strategies:**

| Strategy | Principle | Limit |
|---|---|---|
| **FIFO** (first in, first out) | Drop the oldest messages | ⚠️ The first messages often state **the purpose** of the conversation! |
| **Summary** | Summarize the conversation (and track named entities) | Can lose details |
| **Summary + classifier** (Bae et al.) | Combine the summary with the key information it missed | More complex |
| **Reflection** (Liu et al.) | After each action: insert, merge or **replace** outdated information | More expensive |

> 🤔 **When information contradicts itself**: keep the newest? Let an AI judge decide? It depends on the use case. Contradictions can **confuse** the agent… or give it **multiple perspectives**.

---

# 🎓 Key Takeaways

**On RAG**
- It builds **query-specific context** from external sources.
- It won't disappear with long context windows: it's **more efficient and cheaper**.
- **The retriever is everything**: term-based (BM25, fast and solid) or embedding-based (more powerful, more expensive). In production, combine both with **hybrid search**.
- Optimization levers: **chunking**, **reranking**, **query rewriting**, **contextual retrieval**.

**On agents**
- An agent = **environment + tools**, with the AI as **planner**.
- RAG is a **special case of an agent** (the retriever is a tool).
- Tools serve to **augment knowledge**, **extend capabilities** and **act** (write).
- **Decouple planning from execution**, and add **reflection** (ReAct, Reflexion).
- The more autonomous the agent, the more **serious** its failures can be: security and human oversight are essential.
- Evaluate it on **planning**, **tools** and **efficiency**.

**On memory**
- Three levels: **internal**, **short-term**, **long-term**.
- It enables **personalization**, **consistency** and handling **information overflow**.

> ➡️ **Next up**: RAG and agents only act on the model's **input**. Chapter 7 explains how to **modify the model itself** (finetuning).
