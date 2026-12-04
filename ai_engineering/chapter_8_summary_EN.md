# Chapter 8 — Dataset Engineering

*A study-friendly summary*

---

## 🧭 Before we start: what is this chapter about?

> 💡 **Key idea**
> **A model is only as good as its training data.**
> The best ML team in the world, with infinite compute, can't finetune a good model **without data**.

**The goal of dataset engineering**: build the dataset that lets you train **the best possible model**, ideally **within budget**.

**Why it's become central:**
- fewer companies can afford to train models from scratch, so **data becomes their competitive edge**;
- data work is no longer a side task: there are now **dedicated roles** (labelers, dataset creators, data quality engineers).

> 📊 **A telling number**: for GPT-3, **2 people** were credited for data work. For GPT-4, **80**, not counting contracted annotators!

**Chapter outline**

| Part | Question |
|---|---|
| 1. Curation | What data do you need? How much? What is quality? |
| 2. Acquisition & annotation | Where do you find data? How do you annotate it? |
| 3. Augmentation & synthesis | How do you **generate** data? |
| 4. Processing | How do you inspect, deduplicate, clean and format it? |

> ⚠️ These steps are **not linear**: you'll often go back and forth.
> 💬 The author is blunt: despite tools and best practices, data is mostly **"toil, tears, and sweat."**

> 📝 The chapter focuses on **post-training** (finetuning) data, the most relevant for application developers, with some lessons from pre-training.

---

### 🔄 Sidebar: data-centric AI

| **Model**-centric AI | **Data**-centric AI |
|---|---|
| Improve **models**: new architectures, bigger sizes, new training techniques | Improve **data**: new processing techniques, high-quality datasets |
| *"Given the same dataset (ImageNet), who trains the best model?"* | *"Given the same model, who builds the best dataset?"* |

> 🏆 Data-centric competitions are on the rise: **Andrew Ng**'s contest (2021), **DataComp** (2023–2024), DataPerf, dcbench…

> 💡 In reality, real progress requires investing **in both**.

---

# Part 1 — Data Curation

## 1.1 What data do you need?

> 🎯 **Principle**: training data should **demonstrate the behaviors** you want the model to learn.

**The format depends on the type of training:**

| Training type | Data format |
|---|---|
| Self-supervised finetuning | Text sequences |
| Instruction finetuning | (instruction, response) |
| Preference finetuning | (instruction, winning response, losing response) |
| Reward model | Preference format, **or** ((instruction, response), score) |

### 🧩 Two behaviors that are especially hard to teach

**① Chain-of-Thought reasoning**

To teach a model to reason step by step, the data needs **step-by-step responses**.

> 📈 Adding CoT responses to finetuning data **nearly doubles** accuracy on some tasks (Chung et al.).

> 🍎 **Compare:**
> - **Without CoT**: *"Boiling point of nitrogen?"* → *"-320.4°F"*
> - **With CoT**: *"The cafeteria had 23 apples, used 20 and bought 6 more. How many are left?"* → *"It had 23 apples. It used 20, so 23 − 20 = 3. It bought 6 more, so 3 + 6 = 9."*
>
> 👉 Writing out the full reasoning takes much more effort. So CoT datasets are **rarer**.

**② Tool use**

- **Domain experts** are often brought in (e.g., real personal assistants to train an AI assistant).
- ⚠️ When asked how they work, people **forget steps**. It's better to **watch them**.
- ⚠️ **What's efficient for a human isn't necessarily efficient for an AI**:

  > 🔍 To look something up, a human opens a browser, types the query and clicks each result. An AI sends the query to an API and **processes all results at once**.
  >
  > 👉 Hence the frequent use of **simulations** and **synthetic** data.

- Tool data sometimes needs a **special format**: the AI may send several messages per turn (one to the code interpreter, one to the user). Llama 3 designed a multi-message format with source/destination headers.

### 💬 Single-turn or multi-turn?

| Single-turn data | Multi-turn data |
|---|---|
| Responding to **one** instruction | Learning to **solve a task** over several exchanges (clarifying, correcting…) |
| ✅ Simpler, easier to get | ❌ Requires purpose-built scenarios |

### 🗑️ Curating also means **removing** data

> 🤖 **Example**: users complain the chatbot is **arrogant**. Asked to fact-check a statement, it adds *"it's correct, but the style could be improved"*, then rewrites it unprompted.
>
> 🔎 You find **examples of unsolicited suggestions** in the training data.
>
> ✅ **Fix**: **remove** them, and add examples of fact-checking **without unnecessary rewriting**.

---

## 1.2 The golden trio: quality, coverage, quantity

> 🍳 **The cooking analogy**
> Training a model is like cooking, and data is the **ingredients**.
> - **Quality** = ingredient quality (with spoiled food, no good dish).
> - **Coverage** = the right **mix** of ingredients (not too much or too little sugar).
> - **Quantity** = **how much** of each ingredient you need.

---

### ⭐ A. Quality

> 🎯 **A little high-quality data beats a lot of noisy data.**

| Evidence | Result |
|---|---|
| **Yi** (Young et al., 2024) | **10,000** carefully crafted instructions beat **hundreds of thousands** of noisy ones |
| **LIMA** (Zhou et al., 2023) | Llama 65B finetuned on **1,000** curated examples: answers equivalent to or preferred over GPT-4 in **43%** of cases. But less robust than a commercial product |
| **Llama 3** | Human data is **more error-prone and inconsistent**, especially for nuanced safety policies. The team built **AI-assisted** annotation tools |

**What makes data "high-quality"?**

> 💡 **Short answer**: data that helps you do your job **efficiently and reliably**.

**Long answer, six characteristics:**

| Characteristic | Meaning | Example |
|---|---|---|
| 🎯 **Relevant** | Related to the task | 19th-century legal texts are useless for today's law… but perfect for studying 19th-century law |
| 📐 **Aligned with the task** | Annotations match the requirements | Factual task → accurate annotations. Creative task → creative annotations. Concise answers expected → concise annotations |
| 🔁 **Consistent** | Across examples and annotators | Two essays scored 3/5 should be of comparable quality |
| 🧹 **Correctly formatted** | Matches the expected format | Remove HTML tags, stray whitespace, inconsistent casing or number formats |
| 🦄 **Sufficiently unique** | Few duplicates | Duplicates create bias and contamination |
| ⚖️ **Compliant** | Follows internal policies and the law | No personal data if that's forbidden |

> 📝 The author says "aligned" rather than "accurate": depending on the task, the **accurate** answer isn't always what the user wants.

> ✅ A **good annotation guideline** is essential to get data that's both **aligned** and **consistent**.

---

### 🌈 B. Coverage (or diversity)

> 🎯 The data must cover **the full range of problems** the model will face, **and all the ways** users phrase them.

**Examples:**
- some users write **detailed** instructions, others **short** ones: you need both;
- queries often contain **typos**: include examples with typos;
- the app handles several **programming languages**: include all those your users care about.

**Each application has its own diversity axes:**

| Application | **Unneeded** diversity | **Essential** diversity |
|---|---|---|
| French → English translator | Languages | Topics, lengths, styles |
| International recommendation chatbot | Domains | Languages and cultures |

> ⚠️ More isn't always better: adding **too heterogeneous** data can **hurt** performance (*"The Data Addition Dilemma"*, 2024).

#### 🦙 The Llama 3 case

> 💡 Meta says it plainly: Llama 3's architecture barely changed from earlier versions. The gains came **mainly from data quality and diversity**, plus scale.

**The domain mix changes with the training phase:**

| Domain | Pre-training | Supervised finetuning | Preference finetuning |
|---|---|---|---|
| General knowledge | 50% | 52.66% | **81.99%** |
| Math & reasoning | **25%** | 21.19% | 5.89% |
| Code | **17%** | 14.89% | 6.93% |
| Multilingual | 8% | 3.01% | 5.19% |
| Exam-like | — | 8.14% | — |
| Long context | — | 0.11% | — |

> 🔍 **Notice**:
> - in pre-training and SFT, **math + reasoning + code ≈ half** the data, far more than their share of the internet. This supports the idea that **high-quality code and math** boost **reasoning**;
> - in preference finetuning, they drop to **12.82%**: the goal there is to reflect the **real distribution of user preferences**.

**How do you pick the right mix?**
- reflect **real application usage**;
- or **experiment**: Meta trained small models on each candidate mix to **predict** a large model's performance.

#### 🧪 Quality vs. diversity: the experiment

> Zhou et al. (2023) trained a 7B model on **3 datasets of 2,000 examples**:
> 1. high-quality but **not diverse**;
> 2. diverse but **low-quality**;
> 3. **diverse AND high-quality**. 🏆
>
> 👉 You need **both**.

---

### 🔢 C. Quantity

> 💬 *"Asking how much data you need is like asking how much money you need."* It depends!

- **At one extreme**: an LLM can learn from **a single example** (Howard and Whitaker).
- **At the other**: some teams finetune on **millions** of examples.
- **For comparison**: Llama 3 was pre-trained on **16 trillion** tokens, about 15 billion examples of 2,000 tokens.

> 📝 **Ossification**: with **a huge amount** of data, finetuning can be **worse** than training from scratch. Pre-training **freezes** the weights, which then adapt less well. **Smaller models** are more prone to this.

**Three factors, beyond quality and diversity:**

| Factor | Impact |
|---|---|
| 🛠️ **Technique** | Full finetuning: tens of thousands to millions of examples. **PEFT** (LoRA): a few hundred to a few thousand |
| 🧩 **Task complexity** | Classifying a review as positive/negative < answering questions about financial filings |
| 💪 **Base model** | The closer it is to the goal, the **fewer** examples you need. **Unlike pre-training**, a bigger model needs **less** data here |

> 📊 **OpenAI's experiment**:
> - with **100** examples, more advanced models do **much better** after finetuning;
> - with **550,000** examples, **all** models perform about the same.
>
> 👉 **Little data → PEFT on an advanced model. Lots of data → full finetuning on a smaller model.**

#### 🚦 The right approach: start small

> ✅ Before investing in a big dataset, test with **a small, well-crafted set (about 50 examples)**:
> - good enough? Great!
> - clear improvement? More data will help even more;
> - **no** improvement? A bigger set will **rarely** fix it.
>
> ⚠️ **But be careful before concluding**: a failure can come from elsewhere (learning rate, data quality, prompts). In the **vast majority** of cases, you'll see improvement with just **50–100 examples**.

#### 💡 Tip: reduce how much high-quality data you need

Start with **cheaper** data, then refine with high-quality data:

| From… | …to | Example |
|---|---|---|
| Self-supervised | Supervised | Raw legal documents, then legal Q&A pairs |
| Less-relevant data | Relevant data | Tweet sentiment, then product review sentiment |
| Synthetic data | Real data | Synthetic medical reports, then real ones (⚠️ harder to get right) |

#### 📈 Estimate your needs: the gain curve

Finetune on **25%, 50%, 100%** of your data and plot the curve:
- **steep slope**: doubling your data will bring a **significant gain**;
- **plateau**: doubling your data will bring **almost nothing**.

> 📉 **Diminishing returns**: the first 1,000 examples might add +10 points, the next 1,000 only +5.

> 🌈 **Task diversity matters too**: going from **9 to 282 tasks** clearly improves performance, then gains slow down up to 1,836 tasks (Chung et al., 2022).

> 💰 **And the budget?** $10,000 for annotation at $2 per example = **5,000 examples max**. And every dollar spent on data is a dollar less for compute.

---

# Part 2 — Data Acquisition and Annotation

## 2.1 Where do you find data?

> 🎯 **Goal**: a dataset that's **large** enough, with the **quality** and **diversity** you need, while respecting **privacy** and **regulations**.

**Possible sources**: public data, purchased data, annotation, synthesis.

### 🏆 The best source: your own application

> 💡 Data from your app is **perfectly relevant and aligned**: it matches exactly the distribution you care about.
>
> 🔄 **The data flywheel**: use the data your users generate to **continually improve the product**, which attracts more users, who generate more data…
>
> 😄 The author jokes that she's heard *data flywheel* in so many pitches she wonders whether it's even **legal** to start an AI startup without mentioning it.

### 🧩 In practice: a mix of sources

> 🛠️ **Example of building an (instruction, response) dataset:**
> 1. Find a promising public dataset: **10,000** examples.
> 2. Remove low-quality instructions: **9,000**.
> 3. Set aside the **3,000** poor responses: **6,000** high-quality examples left.
> 4. Rewrite the 3,000 responses by hand: **9,000** high-quality examples.
> 5. Topic X is missing? Create instruction templates and synthesize **2,000** with AI.
> 6. Annotate those 2,000 by hand: **11,000** examples.
>
> ⚠️ **In reality, it's much messier**: you rewrite the annotation guideline, re-annotate, have other annotators fact-check, realize there are too many examples per template and diversity suffers…

### 📚 Public dataset resources

| Resource | Content |
|---|---|
| **Hugging Face**, **Kaggle** | Hundreds of thousands of datasets |
| **Google Dataset Search** | An underrated search engine |
| **Data.gov**, data.gov.in | Government open data |
| **ICPSR** (Univ. of Michigan) | Social science studies |
| **UCI ML Repository**, **OpenML** | Long-standing repositories |
| **AWS Open Data** | Cloud-hosted datasets |
| **lm-evaluation-harness** | 400+ benchmarks, about 2,000 examples each, enough for PEFT |

> ⚠️ **Never fully trust** public data: **inspect it**.
> ⚠️ **Always check the license**, and the **origin**: part of a commercially licensed dataset may come from a source that isn't.

---

## 2.2 Annotation

> 🎯 The hard part isn't annotating, it's **writing the annotation guideline**.

**Questions the guideline must answer:**
- what does a **good** response look like, and **why**?
- can a response be **correct but unhelpful**?
- what's the difference between a **3** and a **4**?

> 😟 **A worrying pattern**: many teams **abandon careful annotation** halfway because of the time it takes, hoping the model will **figure out** the right answers. It sometimes works… but it's too risky for many applications.
>
> 📝 LinkedIn cites annotation guidelines among the **hardest parts** of its AI pipeline.

> ✅ **Good news**: these guidelines are **the same** as for evaluation data (Chapter 4). Another reason to invest in evaluation: your evaluation examples can serve as **seeds** for synthesizing new data.

---

# Part 3 — Data Augmentation and Synthesis

## 3.1 Two concepts to distinguish

| **Augmentation** | **Synthesis** |
|---|---|
| Creates new data **from real data** | Generates data that **mimics** real data's properties |
| 🐱 Flipping a photo of a real cat | 🖱️ Simulating a bot's mouse movements on a web page |

> 📝 Both aim to **automate** data creation. The author often uses "synthesis" for both.

> 💡 **Nothing new**: in software engineering, libraries like **Faker** have long generated fake names, addresses or phone numbers for testing. What's changed is that AI can now produce **complex, realistic** data: doctor's notes, contracts, financial statements, videos…

> ⚠️ Synthetic data **doesn't fully replace** human data. **Mixing** both often gives the best results.

---

## 3.2 Why synthesize data? 5 reasons

| Reason | Explanation | Example |
|---|---|---|
| 📈 **Quantity** | Produce data **at scale** | Rare weather, deep-sea exploration, self-driving car accidents |
| 🌈 **Coverage** | Target specific characteristics | Very short or very long texts, **adversarial** examples, **rare** classes, **deliberately wrong** summaries to train an inconsistency detector (TrueTeacher) |
| ⭐ **Quality** | Sometimes **better** than humans | Tool-use data, complex math problems, **more consistent** preferences (humans vary with mood) |
| 🔒 **Privacy** | Often the **only** option | Fake patient records, fake insurance claims |
| ⚗️ **Distillation** | Train a small model to imitate a big one | See 3.8 |

> 🧪 **Anthropic** (Perez et al., 2022) generated datasets to test **154 AI behaviors** (personality, political views, ethics, biases). Model-written datasets **approach the quality** of human-written ones, and **sometimes exceed it**.

---

## 3.3 Traditional techniques

### 📋 A. Rule- and template-based

**The principle**: a document **template** whose fields a random generator fills in.

> 💳 **Example**: a bank transaction template (ID, date, amount, merchant, location, status…). Many fraud detection models are first trained on **synthetic** transactions to **prove feasibility** before getting access to real data.

**Common uses**: invoices, résumés, tax forms, bank statements, contracts, config files, regex, equations…

> 🏆 **AlphaGeometry** (DeepMind): an Olympiad-level geometry model trained on **100 million** synthetic examples.

### 🔄 B. Simple transformations

**Images**: rotate, crop, scale, partially erase.
> 🐱 A flipped cat is still a cat. AlexNet (2012) showed the value of this technique on ImageNet.

**Text**: replace a word with a synonym.
> *"She's a **fantastic** nurse"* → *"She's a **great** nurse"*

#### ⚖️ Using augmentation to reduce bias

| Original | Augmented |
|---|---|
| She's a fantastic nurse. | **He**'s a fantastic nurse. / She's a fantastic **doctor**. |
| The CEO, **Mr.** Alex Wang… | The CEO, **Ms.** Alexa Wang… |
| My **mom** made dinner. | My **dad** made dinner. |
| **Emily** has always loved the violin. | **Mohammed** has always loved the violin. |

#### 🌪️ Perturbation (adding noise)

> 😱 **The discovery**: a tiny perturbation can **fool** a model.
> - add white noise to a photo of a ship, and the model sees… a car;
> - **"One Pixel Attack"**: changing **a single pixel** fools the model on **68%** of CIFAR-10 images!
> - the risks are real: impersonating an authorized employee, making a self-driving car mistake a divider for a lane.

> ✅ **The countermeasure**: **train on perturbed data**. The model becomes **better and more robust** (ImageNet-C and ImageNet-P: 15 kinds of corruption such as brightness, snow and noise).
> 📝 BERT: **1.5%** of tokens replaced with random words, for a small performance gain.

> 🎨 **Snap** generates variants of its characters (skin color, body type, hairstyle, clothing, expressions) to cover rare cases and **reduce bias**.

### 🎮 C. Simulation

> 💡 **The principle**: instead of collecting data in the real world (expensive, dangerous), **simulate** it.

| Domain | Example |
|---|---|
| 🚗 **Self-driving cars** | A horse on the highway? Simulate it (CARLA, Waymo's SimulationCity) |
| 🤖 **Robotics** | Pouring coffee: simulate many movements, keep only the successful ones |
| 🛠️ **Tool use** | Simulate several action sequences and keep **the most efficient** as the annotated response |
| 💹 **Rare events** | IPOs, bankruptcies, manufacturing defects, extreme climate scenarios |

> ⚖️ **The golden rule of simulation**: a robot that works in simulation may **fail** in reality, but if it **fails in simulation**, it will **almost certainly** fail in reality.
> 📝 The **Sim2Real** field studies how to move from simulation to reality.

---

## 3.4 AI-powered synthesis

### 🎭 AI as a simulator

- **Simulate APIs** without calling them (StableToolBench).
- **Simulate humans**, with **self-play** (playing against yourself):
  > 🎮 OpenAI's Dota 2 bot played the equivalent of **180 years of games per day**. AlphaGo learned from millions of games against itself.
  > 💼 It applies to agents too: AIs **negotiating** with each other, an "angry customer" AI facing a "customer support" AI.

### ✍️ Paraphrasing and translation

> 🔑 *"How do I reset my password?"* becomes:
> - *"I forgot my password."*
> - *"How can I change my password?"*
> - *"Steps to reset a password."*

> 🏆 **MetaMath**: **15,000** math problems rewritten in different ways became **nearly 400,000** examples. Models trained on them beat **larger** models.

**Translation**: from **high-resource** languages to **low-resource** ones (Quechua, Lao…).

> 🔄 **Check with back-translation**: translate X (English) into Y (Lao), then Y back into X′ (English). **If X′ is very different from X, translation Y is probably bad.**

**Even code can be translated** between languages (Llama 3 did this to cover more languages).

### 📚 Synthesis for pre-training or post-training?

> 💡 Synthesis is **far more common in post-training**.
> - **Why?** Pre-training aims to **add knowledge**. AI can **reformulate** existing knowledge, but struggles to **create new** knowledge.
> - Post-training data (instructions, preferences) is also **the most expensive** to produce by hand.
>
> 📝 That said, the internet is already full of AI-generated content, so models are probably already partly pre-trained on synthetic data. And there are datasets like **Cosmopedia**: 25 billion tokens of synthetic textbooks, articles and stories.

**Synthetic preference data**: watch out for **AI judge biases**, like first-position bias.
> ✅ **NVIDIA's trick**: ask the judge **twice with the response order swapped**, and keep the triplet only if the judge picks **the same winner both times**.

---

## 3.5 Instruction data synthesis

You can synthesize **instructions**, **responses**, or **both**.

### Classic methods

**Generating instructions**: start from a list of **topics**, **keywords** or **templates**, and generate N instructions for each (the list itself can be AI-generated).

> 💬 **UltraChat**: ChatGPT generates 30 everyday topics, then 30–50 subtopics for each, then instructions and responses.

> 🦙 **Alpaca** (Stanford): from **175** seed examples (Self-Instruct), GPT-3 generates **52,000** (instruction, response) pairs in the same spirit.

### 🔄 Reverse instruction

> 💡 **The observation**: for an AI, generating a long, high-quality response is **harder** than a short instruction. The longer the response, the higher the risk of **hallucination**.
>
> ✅ **The idea**: start from **long, high-quality, human-written content** (stories, books, Wikipedia) and ask the AI to **generate the instruction** that would have produced it.
>
> 👉 You get high-quality responses, **without hallucinations**.

**Model bootstrapping** (Li et al., 2023):
```
 ① A few seed examples → train a WEAK model
          ↓
 ② The weak model generates instructions for high-quality content
          ↓
 ③ Finetune the weak model on this new data
          ↓
 ④ Repeat until you reach the target level
```
> 🤯 In theory, this lets a model **keep improving on its own**. In practice… that's another story.

### 📏 Synthesizing for longer context

> To go from **8K** to **128K** tokens:
> 1. split long documents into chunks under 8K;
> 2. generate (question, answer) pairs for each chunk;
> 3. train with the **whole long document** as context.
>
> 👉 The model learns to **find information in an extended context**.

### 🦙 Case study: Llama 3's code pipeline

> 🏆 The most impressive pipeline in the chapter, which produced **over 2.7 million** synthetic coding examples for Llama 3.1.

```
 1. 📝 AI generates programming problem descriptions (varied topics)
 2. 💻 AI generates solutions in different languages
       (with good-programming rules + CoT reasoning)
 3. 🧪 AI generates unit tests
 4. 🔍 Verification: parsers + linters (syntax errors) + tests (runtime errors)
 5. 🔧 Failure? The model gets the problem, its faulty solution and the error feedback
       → it fixes the code (about 20% of solutions self-corrected)
 6. 🌐 AI translates code into other languages → filter out what fails tests
 7. 💬 AI generates explanations and documentation
       → filter with BACK-TRANSLATION:
          code → explanation → regenerated code
          Keep only if the regenerated code is faithful to the original
```

> ✅ **Only examples that pass every check** make it into the final dataset.

---

## 3.6 Data verification

> 🎯 Synthetic data is evaluated **like any AI output**: through **functional correctness** and **AI judges**.

> 💡 **The parallel with Chapter 4**: people tend to build applications they can evaluate, and they **tend to synthesize data they can verify**.
> 👉 That's why **code** is the most synthesized data: you can **run it**.

**Verification techniques:**

| Technique | Principle |
|---|---|
| ⚙️ **Functional correctness** | Run the code, pass the tests |
| 🤖 **AI judge** | Score 1–5, or good/bad, or "does it meet these criteria?" |
| 🔎 **Factual inconsistency detection** | Remove likely hallucinated examples (Chapter 4) |
| 🕵️ **AI content detector** | If synthetic data is **easy** to tell from real data, it isn't good |
| 🎓 **Quality classifier** | E.g., predict whether a generated paper would be accepted at NeurIPS, and drop clear rejects |
| 🏷️ **Topic detection** | Remove off-topic examples |
| 📊 **Anomaly detection** | Outliers are often low-quality |
| 📏 **Heuristics** | Empty, too short or too long examples; filtering by keyword, author, date, source |

> 🧪 **Self-Instruct's heuristics**: remove repetitive examples, instructions that are too long or too short, identical instructions with different responses, and outputs that repeat the input.

> 🎯 **The ultimate test**: does the data **improve the model** in real-world conditions? For many models, synthetic data has **passed that test**.

---

## 3.7 Limits of AI-generated data

> ⚠️ Synthetic data will keep growing in importance, but it **probably won't ever fully replace** human data. Here are **four reasons**.

### 1️⃣ Quality control

> 🗑️ *"Garbage in, garbage out"*: poor data in means a poor model out. Without a reliable way to **verify** quality, people hesitate to use synthetic data.

### 2️⃣ Superficial imitation

> 🎭 "Imitation" models copy the teacher's **style** well but struggle with **accuracy** and **generalization** (Gudibande et al., 2023).

> 😱 **Worse, imitation can teach hallucination**: if the teacher can solve complex math problems, the student learns to produce **answers that look like solutions**… without being able to solve the problems.
>
> 📝 The same problem exists with human annotators: if an annotator answers using knowledge the model **doesn't have**, they're teaching it to hallucinate.

### 3️⃣ Model collapse

> 📉 Training a model **recursively** on AI-generated data can cause **irreversible defects** (Shumailov et al., 2023).

**Why?**
> 🎲 Models tend to generate **probable events** ("no cancer") more than **improbable ones** ("cancer").
> With each iteration, common events are **over-represented** and rare events gradually **disappear**.
> 👉 The model **forgets rare cases**.

**But there's hope:**
- collapse is inevitable if the data is **100% synthetic**, but **avoidable by mixing** with real data (Gerstgrasser et al., 2024);
- ⚠️ nobody yet gives **the right proportion**;
- successes exist: **Nemotron-4 340B-Instruct** used **98% synthetic data** in finetuning, and Llama 2-7B nearly matches real data in math with synthetic data. **But over a single iteration.**

> ⚖️ **Bias amplification**: training on older models' outputs can **amplify their biases** (Taori and Hashimoto, 2023).

### 4️⃣ Obscure data lineage

> 🕵️ **Legal risk**: if model X that generates your data was trained on **copyrighted** content, your model may be affected too.
> 📊 **Evaluation risk**: if model X was trained on benchmark B, your results on B are **contaminated**.
>
> 👉 Without clear lineage, it's hard to assess a model's **commercial viability** or **trust** its results.

---

## 3.8 Model distillation

> 📖 **Definition**
> A **small model (the student)** learns to **imitate a large model (the teacher)**. The big model's knowledge is "distilled" into the small one (Hinton et al., 2015).

**Examples:**

| Model | Result |
|---|---|
| **DistilBERT** | **40%** smaller than BERT, keeps **97%** of its capabilities, **60%** faster |
| **Alpaca** | Llama-7B finetuned on text-davinci-003 data (175B): similar behavior at **4%** of the size |
| **BuzzFeed** | Flan-T5 + LoRA + text-davinci-003 data: **−80%** inference cost (performance not specified) |

> ⚠️ **Not every license allows it.** Many forbid using a model's outputs to train another, especially a competitor.

### 🔄 Synthetic doesn't mean distillation

> 💡 **Distillation** assumes the teacher is the student's **gold standard**. But a student can also **surpass** its teacher!
>
> 🏆 **Nemotron-4** (NVIDIA): a **340B** model finetuned on data generated by **Mixtral-8x7B**, a **smaller** model. Result: **the student beats the teacher** on many tasks.

> 🦙 **Llama 3's lesson**:
> - training **indiscriminately** on its own generated data **doesn't help**, and can even **hurt** the model;
> - but by **verifying** quality and keeping only **validated** data, you can **keep improving a model** with its own data.

---

# Part 4 — Data Processing

> 💡 **The author's tip**: read **model papers** that detail their data. They're full of practical advice.

### ⚡ Three efficiency tips

> With lots of data, each step can take **hours or even days**.
> 1. **Step order is flexible**: do the cheapest first (if deduplication is faster than cleaning, deduplicate first).
> 2. **Do trial runs** on a sample before processing everything.
> 3. **Never modify data in place**: keep a copy of the original, because another team may need it processed differently, and a **bug** can corrupt everything.

---

## 4.1 🔍 Inspect your data

**Start with the basics**: where does the data come from? How was it processed? What has it been used for?

**Plot distributions:**
- common tokens, input lengths, response lengths;
- special tokens? topics? languages? Are they relevant to your task?
- **by source, by date, by annotator**.

> 🧪 **A creative example** (Microsoft, 2023): compare GPT-3 and GPT-4 via the distribution of **(verb, noun)** pairs and **response length**. GPT-4 has **more varied** verb-noun pairings and **longer** responses.

**Questions to ask:**
- do certain question types get longer responses or higher scores?
- are there **outliers**? Where do they come from?
- do **each annotator**'s scores follow the expected distribution? Do some give shorter responses or more generous scores?
- with multiple annotations per example: what's the **inter-annotator disagreement**? Resolve conflicts.

### 👀 Manual inspection, the most rewarding activity

> 💬 **Greg Brockman** (OpenAI co-founder): *"Manual inspection of data has probably the highest value-to-prestige ratio of any activity in machine learning."*

> ⏱️ **The author's experience**: **15 minutes** staring at the data has often saved her **hours** of headaches.

**How to do it:**
- do the examples **make sense**?
- **annotate a few yourself** and compare with the existing annotations;
- **fact-check** the responses;
- same query with different responses? Same response for different queries?

---

## 4.2 🔁 Deduplicate

**Why it matters:**

> 🖍️ **Example**:
>
> | Product | Price |
> |---|---|
> | red pencil | $20 |
> | green compass | $2 |
> | red pencil | $20 ← duplicate |
> | red pencil | $20 ← duplicate |
> | green pencil | $1 |
>
> 👉 The model may conclude that **anything red is expensive**!

**The damage duplicates do:**
- they **skew the distribution** and introduce **bias**;
- they **contaminate the test set** (one example in training, its duplicate in testing);
- they waste time and compute.

> 😱 **Anthropic study**: repeating **0.1%** of the data **100 times** drops an **800M**-parameter model to the level of a **400M** model, even though **90%** of the other tokens remain unique!

**Types of duplicates (for documents):**
- the **whole document** duplicated;
- **within** a document (the same paragraph twice);
- **across documents** (the same famous quote everywhere).

> 🤔 **You decide what counts as a duplicate**: at the document, paragraph, sentence or token level? Exact match, or is 80% overlap enough? Two lists with the same items in a different order?

**Methods:**

| Method | Principle | Cost |
|---|---|---|
| **Pairwise comparison** | Compare each example to every other (exact, n-gram, fuzzy, semantic) | ❌ Expensive at scale |
| **Hashing** | Put examples into buckets and compare only within the same bucket (**MinHash**, **Bloom filter**) | ✅ Efficient |
| **Dimensionality reduction** | Reduce dimensions, then compare (vector search techniques) | ✅ Efficient |

> 🛠️ Libraries: dupeGuru, Dedupe, datasketch, TextDistance, TheFuzz, deduplicate-text-datasets.

---

## 4.3 🧹 Clean and filter

**① Remove extraneous formatting**
> 🏆 **Databricks**: removing extraneous Markdown and HTML improved accuracy by **20%** and cut input length by **60%**!

**② Remove non-compliant content**: personal data, sensitive data, copyrighted content, toxic content, forbidden fields (zip code, name, gender…).

**③ Remove low-quality data** (see verification techniques).

> 🔎 **Manual inspection reveals unexpected heuristics**: annotations made in the **second half** of a session are **lower quality**, probably due to boredom or fatigue (Kern et al., 2024).

**④ More data than your budget allows?** Keep the most useful:
- **active learning**: pick the examples the model will learn most from;
- **importance sampling**: pick the examples most important to the task;
- Meta (Sorscher et al., 2022): good **data-pruning** metrics can **sharply reduce** deep learning costs.

---

## 4.4 📐 Format

Every model has its own **tokenizer** and **chat template** (Chapter 5). A wrong template causes **strange bugs**.

### 💡 From few-shot prompt to finetuning

> **Before (3-shot prompt with the base model)**:
> ```
> Label the following item as either edible or inedible.
> Item: burger    → Label: edible
> Item: car       → Label: inedible
> Item: mushroom  → Label: edible
> Item: {INPUT}   → Label:
> ```
>
> **Finetuning data**: each example from the prompt becomes a training example.
>
> | Input | Output |
> |---|---|
> | burger --> | edible |
> | car --> | inedible |
> | mushroom --> | edible |
>
> **After finetuning**, the prompt becomes just:
> ```
> {INPUT} -->
> ```
>
> 👉 **Much shorter**, so fewer tokens and lower cost.

> 📝 In finetuning, instructions usually no longer need a **task description** or **examples**: with enough data, the model learns the behavior **directly**.

### ⚠️ The format trap at inference

> If training uses `burger -->`, then **all of these prompts cause trouble**:
> - `burger`: missing arrow;
> - `Item: burger -->`: extra prefix;
> - `burger --> `: extra trailing space.
>
> ✅ **The inference prompt must match the training format exactly.**

---

# 🎓 Key Takeaways

**On principles**
- **Model quality = data quality.** Data has become **the competitive edge**.
- The principle is simple: think through the **behaviors** to teach, then build data that **demonstrates** them.
- Curating also means **removing** data that teaches bad behaviors.

**On the golden trio**
- ⭐ **Quality**: a little high-quality data beats a lot of noisy data (LIMA: 1,000 examples). Six characteristics: **relevant, aligned, consistent, well-formatted, unique, compliant**.
- 🌈 **Coverage**: reflect the **real diversity** of usage. You need **quality AND diversity**.
- 🔢 **Quantity**: depends on technique, task and base model. **Start with about 50 examples** and plot the **gain curve**.

**On acquisition**
- The best source is **your own users** (*data flywheel*).
- The **annotation guideline** is the hardest part, and it's **the same** as for evaluation.
- Always check **licenses and origins** of public data.

**On synthesis**
- It improves **quantity, coverage, quality**, protects **privacy** and enables **distillation**.
- Techniques: **rules**, **transformations**, **perturbation**, **simulation**, **AI** (paraphrasing, translation, self-play, reverse instruction).
- People synthesize what they can **verify**, hence **code** dominates (Llama 3 pipeline).
- Four limits: **quality**, **superficial imitation**, **model collapse** (mix with real data!) and **obscure lineage**.

**On processing**
- **Inspect** (15 minutes looking at data can save hours), **deduplicate**, **clean**, **format**.
- The inference format must **match the training format exactly**.

> 💬 **The author's closing thought**: you can automate data generation, but you can't automate **thinking through** the data you want, writing annotation guidelines, or **paying attention to details**.
> But hard problems lead to **creative** solutions, and dataset design calls for plenty of them.

> ➡️ **Next up**: you have a great model. How do you **serve** it efficiently? Chapter 9 covers **inference optimization** (latency and cost).
