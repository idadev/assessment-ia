# Chapter 7 — Finetuning

*A study-friendly summary*

---

## 🧭 Before we start: what is this chapter about?

Chapters 5 and 6 adapted a model **through its input**: instructions, context, tools.

Finetuning adapts the model **from the inside**, by **changing its weights**.

> 📖 **Definition**
> Finetuning means adapting a model to a specific task by **further training** all or part of the model.

**What is it for?**
- improving **domain capabilities** (coding, medical questions…);
- strengthening **safety**;
- and most often, improving **instruction-following**, especially **output styles and formats**.

**The main problem**

> ⚠️ Finetuning takes **a lot of memory**. For today's models, naive finetuning often exceeds what **a single GPU** can hold.
> 👉 Most techniques in this chapter aim to **reduce that memory**.

**Chapter outline**

| Part | Question |
|---|---|
| 1. Overview | What is finetuning? |
| 2. When to finetune | Should you? Finetuning or RAG? |
| 3. Memory bottlenecks | Why does it need so much memory? |
| 4. Techniques | PEFT, LoRA, QLoRA |
| 5. Model merging | Combining several models into one |
| 6. Tactics | Practical choices and hyperparameters |

> 💬 The author warns: this is the most technical chapter in the book. **Feel free to skip** the parts that go deeper than you need.

---

# Part 1 — Overview

## 1.1 Finetuning as transfer learning

You start from a **base model** that has **some** of the capabilities you need, and bring it up to the level **your task** requires.

This is **transfer learning**, an idea from 1976: reuse what was learned on one task to learn a related task faster.

> 🎹 **Analogy**: knowing piano makes it easier to learn another instrument.

> 🌍 **An early big success**: Google's translation system (2016) translated directly from **Portuguese to Spanish**… without a single Portuguese–Spanish example in its data. It transferred what it knew from Portuguese–English and English–Spanish.

### Why it's so useful for LLMs

```
 Pre-training                       Finetuning
 (text completion)        ──▶      (specialized task)
 ABUNDANT data                      SCARCE data
                                    e.g., legal Q&A, text-to-SQL
```

Transfer improves **sample efficiency**: the model learns from **fewer examples**.

> 🧮 Training a legal model from scratch: **millions** of examples.
> Finetuning a good base model: sometimes **a few hundred**.

> 💡 **One way to see it** (InstructGPT, OpenAI, 2022): finetuning **unlocks** capabilities the model already has but that prompting alone can't reach.

> 📝 Finetuning isn't the only form of transfer. There's also **feature-based transfer**: one model extracts embeddings that another model uses. It's very common in computer vision (ImageNet features).

---

## 1.2 The different forms of finetuning

> 💡 Any training that happens **after pre-training** is finetuning, so it comes in many forms.

| Type | Data | Example |
|---|---|---|
| **Continued pre-training** (self-supervised) | **Cheap** raw text related to the task | Raw legal documents before Q&A pairs |
| **Supervised finetuning (SFT)** | **Expensive** (instruction, response) pairs | Book summaries, classification |
| **Preference finetuning** | (instruction, winning response, losing response) | Aligning with human preferences (RL) |
| **Infilling finetuning** | Fill-in-the-blank text | Text editing, code debugging |
| **Long-context finetuning** | Long sequences | Code Llama: from 4,096 to 16,384 tokens |

> ⚠️ Long-context finetuning is **harder**: it requires architecture changes (positional embeddings), and the model may **get worse on short inputs**.

**Who finetunes?**
- **Model developers**: they post-train before release, sometimes in several versions.
- **Application developers**: they usually start from a model **that's already post-trained**.

> ✅ The more **refined** the starting model and the **closer** it is to your task, the less work you'll have.

---

# Part 2 — When to Finetune

> 🎯 **The core message**
> Finetuning needs far more resources than prompting: **data**, **hardware** and **ML skills**. So it's usually attempted **after** thorough prompting experiments.
> But the two aren't exclusive: in practice, you often combine them.

## 2.1 ✅ Good reasons to finetune

**① Improving quality**, in general or on a specific task.
Typical case: **structured outputs** (JSON, YAML).

**② Your task is poorly covered by the model.**
> 🗄️ A model good at standard SQL may fail on a **rare SQL dialect**, or on **customer-specific** queries. Finetuning on that data helps.

**③ Mitigating bias.**
> 👩‍💼 A model that always gives CEOs male names can be corrected with a dataset featuring many female CEOs.
> Finetuning on text written by women reduces gender bias, and on text by African authors, racial bias (Garimella et al., 2022).

**④ Making a small model as good as a big one.**
**Small models** are finetuned far more often: less memory, cheaper and faster in production.

> 🏆 **Grammarly**: finetuned Flan-T5 models beat a GPT-3 variant specialized in text editing while being **60× smaller**, using only **82,000** training pairs.

> 📝 **Distillation** means training a small model to imitate a big one, using data generated by the big one (see Chapter 8).

**⑤ Open source makes it viable.** There are now high-quality open models of every size for every domain.

---

## 2.2 ❌ Good reasons NOT to finetune

> 💡 Many of finetuning's gains can **also** be achieved with good prompts, good context and structured-output techniques.

**① You gain on one task, lose on others.**

> 🛒 A model handles three query types: recommendations ✅, feedback ✅, order changes ❌.
> You finetune it on order changes, which get better… but the other two **get worse**.
>
> **Fixes**: finetune on **all** tasks, use **one model per task**, or **merge** models (see Part 5).

**② The up-front investment is heavy.**
- **Data**: annotation is slow and expensive, especially when it needs domain experts.
- **Skills**: choosing a base model, optimizers, learning rates, over- and underfitting, monitoring training…
- **Serving**: self-host or use an API? Inference optimization is far from trivial (Chapter 9).

**③ Maintenance never ends.**
New base models come out **faster** than you can improve yours.

> 🤔 If a new model beats your finetuned one, how big a gap justifies switching? And what if it doesn't beat it yet, but might after finetuning?

### 🧪 The story the author hears again and again

> Someone says prompting **doesn't work** and insists on finetuning.
> On closer look: **minimal, unsystematic** prompt experiments, vague instructions, unrepresentative examples, poorly defined metrics.
> Once the prompting process is fixed… **prompting is enough**.

> ✅ **Rule**: **always** start with prompting (Chapter 5). Only go further if it's **truly** insufficient.

### 🏦 The BloombergGPT case

> **March 2023**: Bloomberg launches **BloombergGPT**, a 50-billion-parameter finance model. Estimated compute cost: **$1.3M–2.6M**, excluding data.
>
> **The same month**, OpenAI releases GPT-4, which **clearly beats it** on finance benchmarks, zero-shot:
>
> | Model | FiQA (F1) | ConvFinQA (accuracy) |
> |---|---|---|
> | GPT-4 (zero-shot) | **87.15** | **76.48** |
> | BloombergGPT | 75.07 | 43.41 |

> ⚠️ **Lesson**: be wary of the "general models are bad at my domain" argument. As they improve, they **also** get better at specialized domains.
> (Nuance: BloombergGPT may work well for Bloomberg's internal use cases, and the team gained valuable experience.)

### 💰 A finetuning benefit that's lost its edge

Before **prompt caching**, finetuning let you shorten prompts: instead of repeating examples in every request, you "taught" them to the model.

With prompt caching (Chapter 9), that argument is weaker. But the number of examples in a prompt is still **capped by the context length**, while finetuning has **no limit**.

---

## 2.3 🥊 Finetuning or RAG?

This is **the** question the author hears most often. To answer it, look at **why the model fails**.

### The diagnosis

| Failure type | Symptoms | Fix |
|---|---|---|
| 📚 **Information-based** | Wrong or **outdated** answers; the model lacks the info (private data) or it's too old | **RAG** |
| 🎭 **Behavior-based** | Correct but **irrelevant** answers, **wrong format**, code that doesn't compile | **Finetuning** |

> 🎤 **Information failure example**: *"How many studio albums has Taylor Swift released?"* The model says 10 instead of 11, because its cutoff date is before the latest album.

> 📋 **Behavior failure example**: accurate technical specs that **lack the detail** your teams need.

> 🧩 **Semantic parsing** (natural language → structured format) often calls for finetuning, especially for **rare** syntaxes (a little-known tool's DSL, a complex syntax).

### 🔑 The line to remember

> ## **Finetuning is for FORM. RAG is for FACTS.**

- **RAG** brings in external knowledge and **reduces hallucinations**.
- **Finetuning** teaches the model **syntaxes and styles**. With low-quality data, it can even **worsen** hallucinations.

### What the numbers say (Ovadia et al., 2024)

On current-events questions:

| | Base | Base + RAG | Finetuned | Finetuned + RAG |
|---|---|---|---|---|
| Mistral-7B | 0.481 | **0.875** | 0.504–0.588 | 0.810–0.830 |
| Orca 2-7B | 0.456 | **0.876** | 0.511–0.566 | 0.820–0.826 |

> 📊 **Findings**:
> - RAG beats finetuning;
> - **RAG + base model** even beats **RAG + finetuned model**: finetuning degraded other capabilities;
> - on MMLU, adding RAG to a finetuned model only helps **43% of the time**.

### What if the model has both kinds of problems?

> ✅ **Start with RAG**: it's simpler (no training data to curate, no model to host).
> And start with **simple** RAG (BM25) before moving to vector databases.

---

## 2.4 🗺️ A typical path

> ⚠️ **First of all**: define your evaluation criteria and pipeline (Chapter 4). You'll use them **at every step**.

```
 ① Prompting only (best practices, versioned prompts)
          │
          ▼
 ② Add examples to the prompt (1 to 50 depending on the case)
          │
          ▼
 ③ Model lacks information? → simple RAG (BM25)
          │
          ▼
 ④ Depending on remaining failures:
     ├── still INFORMATION issues → advanced RAG (embeddings, hybrid)
     └── BEHAVIOR issues          → FINETUNING
          │
          ▼
 ⑤ Combine RAG + finetuning for more gains
```

> 💡 **Where does the complexity go?**
> - Advanced RAG makes **inference** more complex (more components in the pipeline).
> - Finetuning makes **model development** more complex, but inference stays the same.

---

# Part 3 — Memory Bottlenecks

> 💬 Technical part. If you skip it, here's what matters:

> 🎯 **Key takeaways**
> 1. Memory is a **bottleneck** for inference and even more for **training**.
> 2. Three factors drive finetuning memory: **number of parameters**, **number of trainable parameters** and **numerical format**.
> 3. Fewer trainable parameters = less memory. That's the motivation for **PEFT**.
> 4. **Quantization** (fewer bits per value) reduces memory simply and effectively.
> 5. **Inference** uses as few bits as possible (16, 8, even 4).
> 6. **Training** is more precision-sensitive, hence **mixed precision**.

---

## 3.1 Backpropagation and trainable parameters

| Phase | Parameters updated |
|---|---|
| Pre-training | **All** |
| Inference | **None** |
| Finetuning | **Some or all** (the rest are "frozen") |

### How a network learns: backpropagation

Each training step has **two passes**:

```
  ➡️ FORWARD PASS   : input ──▶ compute ──▶ output
  ⬅️ BACKWARD PASS  : update the weights based on the error
```

**The backward pass in 3 steps:**
1. **Compare** the output with the expected result. The gap is the **loss**.
2. **Compute** each parameter's contribution to the error: the **gradient** (one per trainable parameter).
3. **Adjust** each parameter based on its gradient. That's the **optimizer**'s job (SGD, **Adam**: by far the most used for transformers).

> 💡 **Why training needs more memory**: each trainable parameter carries its **gradient** and **optimizer states**. More trainable parameters means more memory.

> 📝 Inference runs only the forward pass. Training runs both.

---

## 3.2 Memory math (back-of-the-napkin formulas)

### 🔍 For inference

Let **N** be the number of parameters and **M** the memory per parameter.

```
Model weights        = N × M
+ activations & key-value cache ≈ 20% of weights
──────────────────────────────────────
Inference memory     ≈ N × M × 1.2
```

> 🧮 **Example**: 13B-parameter model, 2 bytes per parameter
> - weights: 13B × 2 = **26 GB**
> - total: 26 × 1.2 = **31.2 GB**

> 😱 A **70B** model at 2 bytes needs **140 GB** just for its weights.

### 🏋️ For training

```
Training memory = weights + activations + gradients + optimizer states
```

**Per trainable parameter**, you need 1 gradient plus optimizer states:

| Optimizer | States per parameter | Total values |
|---|---|---|
| Vanilla SGD | 0 | 1 |
| Momentum | 1 | 2 |
| **Adam** | 2 | **3** |

> 🧮 **Example with Adam, 2 bytes per value**:
> - **13B** trainable parameters: 13B × 3 × 2 = **78 GB**
> - **1B** trainable parameters: 1B × 3 × 2 = **6 GB**
>
> 👉 Hence the value of **reducing trainable parameters**.

> ⚠️ **Watch out for activations**: stored for gradient computation, they can weigh **far more** than the weights themselves.
> 💡 **Fix**: **gradient checkpointing** (activation recomputation). Instead of storing activations, you **recompute** them when needed. Less memory, but **slower** training.

---

## 3.3 Numerical representations

Each value takes a certain number of bits. **Halving that number halves the memory for the weights.**

### Common formats

| Format | Bits | Bytes | Note |
|---|---|---|---|
| FP64 | 64 | 8 | Double precision, rare in neural networks |
| **FP32** | 32 | 4 | Single precision, the historical standard |
| **FP16** | 16 | 2 | Half precision |
| **BF16** | 16 | 2 | Designed by Google (TPUs) |
| TF32 | 19 (!) | — | Designed by NVIDIA (GPUs) |
| INT8 / INT4 | 8 / 4 | 1 / 0.5 | Integers, increasingly popular |

### Range vs. precision: the trade-off

In a float format, bits are split into:
- 1 **sign** bit;
- **range** bits: which values can be represented;
- **precision** bits: how finely.

> 🔬 **FP16 vs. BF16**: same number of bits, different split.
>
> | FP32 value | FP16 | BF16 |
> |---|---|---|
> | 1234.56789 | 1235.0 (0.035% change) | 1232.0 (0.208% change) |
> | 123456.789 | **INF** ❌ (out of range) | 123392.0 ✅ |
>
> 👉 **BF16** has **more range** but **less precision** than FP16.

> ⚠️ **A real-world trap**: Llama 2 was released in **BF16**. Many teams loaded it in **FP16**… and found the model much worse than advertised.
> ✅ **Always load a model in its intended format.**

---

## 3.4 Quantization

> 📖 **Definition**
> **Quantization** means reducing precision: moving to a format with **fewer bits**.
> A 10B-parameter model goes from **40 GB** (32 bits) to **20 GB** (16 bits).

✅ Simple, cheap, very effective, and it works across tasks and architectures.

> 📝 Strictly speaking, quantization means converting to **integers**. In practice, the word covers any precision reduction.

**Two questions to ask:**
- **What to quantize?** Mostly **weights** (more stable impact than activations).
- **When?** During training, or **after** (PTQ, Post-Training Quantization, by far the most common).

### 🔍 Inference quantization

It's **now standard**: train in high precision, then reduce precision for serving.

- **LLM.int8()** (8 bits) and **QLoRA** (4 bits): work by Dettmers et al.
- **Apple**: a mix of 2 and 4 bits, **3.5 bits per weight** on average, for on-device models.
- **NVIDIA Blackwell**: 4-bit float inference.
- Below 8 bits: minifloats (FP8, FP4) or, more commonly, integers (INT8, INT4).

> 🤯 **How far can it go?** **BitNet b1.58** (Microsoft, 2024) uses **1.58 bits per parameter** and matches 16-bit Llama 2 up to 3.9B parameters.

**Benefits**:
- less memory;
- **larger batches** (more inputs processed in parallel);
- **faster** computation (adding 16 bits is faster than 32), unless format conversion costs too much.

**The risk**: each conversion slightly changes values. Many small changes can eventually **degrade** the model, and out-of-range values become **infinity**.

> 💡 PyTorch, TensorFlow and Hugging Face offer PTQ **in a few lines**. Some devices (TF Lite, PyTorch Mobile) only accept quantized models.

### 🏋️ Training quantization

Two goals:
1. get a model that **stays good in low precision**;
2. **reduce training cost and time**.

| Technique | Principle | Goal 1 | Goal 2 |
|---|---|---|---|
| **QAT** (Quantization-Aware Training) | **Simulate** low precision during training | ✅ | ❌ (can even slow training) |
| **Low-precision training** | **Actually** compute in low precision | ✅ | ✅ |

> 🏆 **Character.AI** trains its models **entirely in INT8**.
> ⚠️ It's hard: backpropagation is **sensitive** to small rounding errors, which accumulate.

**Mixed precision** (the most common):
- a copy of the weights stays in **high precision**;
- gradients and activations are in **low precision**;
- sensitive parts can stay in high precision (e.g., LLM-QAT: weights in 4 bits, embeddings in 16 bits);
- **AMP** (Automatic Mixed Precision) automates the choice.

> 💡 **Common scenario**: pre-training is done in high precision by a well-funded organization, then finetuning is done in low precision by developers with fewer resources.

---

# Part 4 — Finetuning Techniques

## 4.1 From full finetuning to PEFT

### Full finetuning

You update **all** parameters. It's like training, except you start from **already-trained weights** instead of random ones.

> 🧮 **7B model in FP16, with Adam:**
> - weights: 7B × 2 = **14 GB**
> - gradients and optimizer states: 7B × 3 × 2 = **42 GB**
> - total: **56 GB**, **not counting activations**!
>
> 💻 A consumer GPU has **12–24 GB** (48 GB at the high end). **It doesn't fit.**

> 📝 Another route: use the available memory better, e.g., offloading part of it to the CPU (**DeepSpeed**).

### Partial finetuning

You **freeze** some layers and train only the rest (often the last ones, which are more task-specific).

> ❌ **Problem**: it's **parameter-inefficient**. With BERT, you need to update about **25%** of parameters to match full finetuning.

### 💡 PEFT (Parameter-Efficient FineTuning)

> 🎯 **The goal**: get performance **close to full finetuning** with **orders of magnitude** fewer trainable parameters.

**The founding idea** (Houlsby et al., 2019): **insert small modules** (*adapters*) into the model, and train **only** those.

> 🏆 **Result**: within **0.4%** of full finetuning with only **3%** of the trainable parameters.

| ✅ Pros | ❌ Con (of early adapters) |
|---|---|
| Little memory, so affordable hardware | Extra layers, so **slower inference** |
| **Data-efficient**: a few thousand examples can be enough | |

---

## 4.2 The two PEFT families

### 🔌 Family 1 — Adapter-based ("additive") methods

You **add parameters** to the model.

- **LoRA**: by far the most popular (see below)
- **BitFit**, **IA3** (strong at multi-task, sometimes beats LoRA), **LongLoRA** (extends context)

### 🎛️ Family 2 — Soft prompts

You add **special trainable tokens** to the input.

| Hard prompt (classic) | Soft prompt |
|---|---|
| Human-readable ("write", "a"…) | Continuous vectors, **not readable** |
| Static, not trainable | **Optimized** through backpropagation |

> 💡 It's a **middle ground between prompt engineering and finetuning**.
> Variants: **prefix-tuning**, **P-Tuning**, **prompt tuning**. They differ mainly in **where** the soft prompts are inserted.
> 😅 The author admits she's never met anyone who could explain their differences on the spot!

### 📊 Who's winning?

The author analyzed 1,000+ issues on the `huggingface/peft` GitHub repo: **LoRA dominates by far**. Soft prompts draw growing interest from people who want more than prompting without investing in full finetuning.

---

## 4.3 🌟 LoRA (Low-Rank Adaptation)

### The principle

> 🎯 **The difference from early adapters**: LoRA adds **no inference latency**, because its modules can be **merged** back into the original layers.

**How it works, for a weight matrix W (dimension n × m):**

```
  1. Pick a (small) rank r
  2. Create two small matrices:  A (n × r)  and  B (r × m)
  3. Their product A×B has the same size as W
  4. New matrix:  W' = W + (α/r) × A×B
  5. During finetuning: train ONLY A and B. W stays frozen.
```

### 💡 Low-rank factorization, in plain terms

> 🧮 A **9 × 9** matrix has **81** parameters.
> It can be approximated by multiplying a **9 × 1** matrix and a **1 × 9** matrix: only **18** parameters.
>
> - It's an **approximation**: some information is lost.
> - The higher the **rank**, the more information is preserved.

> 🏆 **On GPT-3**, LoRA matches or beats full finetuning on several tasks with **about 4.7 million** trainable parameters, **0.0027%** of the total!

### 🤔 Why does it work?

It's a fair question: if learning a behavior takes **many** parameters and lots of data, why does changing it take **so few**?

> 💡 **Explanation**: LLMs have many parameters but a **very low intrinsic dimension**.
> Pre-training effectively **compresses** the model, and **the bigger and better-trained a model is, the lower its intrinsic dimension**.
> 👉 **The better a model is pre-trained, the easier it is to finetune** with few parameters and little data.

**So why not pre-train in low rank from the start?**
- It works at small scale (SqueezeNet matches AlexNet with 50× fewer parameters).
- Recent attempts exist: **ReLoRA** (up to 1.3B), **GaLore** (good results at 1B, promising at 7B).
- But if full-rank pre-training is **precisely what lowers** the intrinsic dimension, it's still needed before low rank can work.

### ⚙️ Configuring LoRA

**Question 1: which matrices should LoRA be applied to?**

LoRA is mostly used on transformers, on the **4 attention matrices**: query (**Wq**), key (**Wk**), value (**Wv**) and output projection (**Wo**).

> 🧪 **GPT-3 experiment** (budget of 18M trainable parameters):
>
> | Matrices | Wq | Wv | Wq + Wv | **All 4** |
> |---|---|---|---|---|
> | Rank | 8 | 8 | 4 | **2** |
> | WikiSQL | 70.4 | 73.0 | 73.7 | **73.7** |
> | MultiNLI | 91.0 | 91.0 | 91.3 | **91.7** |
>
> 👉 Better to use **several matrices with a small rank** than **one with a large rank**.
> 👉 If you can only pick two: **query and value**.

> 💡 In practice, also applying LoRA to **feedforward** layers often gives better results (Databricks).

**Question 2: which rank?**

> ✅ A **small rank (4–64)** is usually enough.
> 😮 Surprise: **increasing r doesn't necessarily help**, and can even cause **overfitting**.
> (Counterexample: Raschka got his best results with r = 256.)

**Question 3: what value for α?**
α sets the **weight** of A×B in the merge. The α/r ratio is often **between 1:8 and 8:1**. You need to experiment.

### 🚀 Serving LoRA models

**Two options:**

| | Option 1: merge before serving | Option 2: keep A, B and W separate |
|---|---|---|
| Latency | ✅ No added latency | ❌ Some latency (merged on the fly) |
| Best for | **A single** model | **Many** models on the same base |

> 🧮 **100 customers, 100 LoRA models** (4096 × 4096 matrix, rank 8):
> - **Option 1**: 100 full matrices, **1.68 billion** parameters.
> - **Option 2**: 1 full matrix + 100 (A, B) pairs, **23.3 million** parameters.
>
> 👉 **About 70× less storage**, and switching customers only requires loading the small adapter.

> 📱 **Apple** uses several LoRA adapters on **one 3B model**, one per iPhone feature, all quantized and running **on-device**.

> 🔄 LoRA adapters are **modular, shareable and reusable** (Hugging Face, AdapterHub).

**LoRA's drawbacks:**
- slightly **weaker** performance than full finetuning;
- trickier to implement for **less popular** models (you need to understand the architecture). For common models, frameworks (PEFT, Axolotl, unsloth, LitGPT) support it out of the box.

---

## 4.4 QLoRA: quantized LoRA

> 💡 **Observation**: a LoRA adapter is **tiny** compared to the model's weights.
>
> | Model | Weights (16 bits) | LoRA adapter |
> |---|---|---|
> | Llama 2 (13B) | 26 GB | **6.55 MB** |
> | GPT-3 (175B) | 350 GB | **37.7 MB** |
>
> 👉 Shrinking LoRA further barely helps. It's better to **quantize the base model**.

**QLoRA** (Dettmers et al., 2023):
- stores weights in **4 bits** (the **NF4** format, suited to the normal distribution of pre-trained weights);
- converts them back to **BF16** for computation;
- uses **paged optimizers** that spill over to the CPU when the GPU is full.

> 🏆 **Result**: finetune a **65B** model on **a single 48 GB GPU**!
> The **Guanaco** models (Llama finetuned with QLoRA): Guanaco 65B was often **preferred over ChatGPT** (Elo 1022 vs. 966, May 2023).

> ⚠️ **Limit**: NF4 quantization is expensive, and training can be **slower**.
> Other variants: QA-LoRA, ModuLoRA, IR-QLoRA.

---

# Part 5 — Model Merging

## 5.1 The idea

> 📖 **Finetuning** creates a custom model by **changing one** model.
> **Merging** creates a custom model by **combining several** models.

> 💡 **Bonus**: without extra finetuning, merging can be done **without GPUs**, which makes it accessible to indie developers.

**What you gain:**
- **better performance**:
  > 🧩 one model handles the first 60% of questions well, another the last 60%. Merged, they might get 80% right.
- **less memory**: two models for two tasks become one lighter model (ideal with adapters on the same base).

## 5.2 Use cases

### 🎯 Multi-task finetuning

| Approach | Principle | Problem |
|---|---|---|
| **Simultaneous** | All tasks in one dataset | Harder, needs more data and training |
| **Sequential** | Task A, then B, then C… | **Catastrophic forgetting**: the model forgets A while learning B |
| **Merging** ✅ | Finetune on each task **in parallel**, then **merge** | Less forgetting, each task learned better |

### 📱 On-device deployment

Phones, cars, watches, warehouse robots… Memory is limited there. A merged **multi-task** model takes less space than several models.

> 💡 Useful when data **can't leave the device**, when **internet is unreliable**, or to **cut server costs**.

### 🌐 Federated learning

Several copies of a model learn on different devices, then you **merge** them into a new base model.

### ⚖️ Merging vs. ensembling: what's the difference?

| **Ensembling** | **Merging** |
|---|---|
| Combines **outputs** | Combines **parameters** |
| Each model stays intact | You get a single new model |
| Several inference calls per request, so **more expensive** | One call |

> 📊 Many models at the top of Hugging Face's Open LLM Leaderboard are **merged models**.

---

## 5.3 The three merging approaches

> ⚠️ Many techniques are **experimental**. The author focuses on the broad approaches.

### ➕ Approach 1 — Summing

**a) Linear combination**

An average, possibly weighted, of the weights:

```
Merged = (wA × A + wB × B) / (wA + wB)
```

> 😮 It's simple, yet **surprisingly effective**. **Model soups** (Wortsman et al., 2022) average finetuned models and gain accuracy **with no extra inference cost**.

> 💡 **Task vectors**
> Task vector = finetuned model **−** base model. It captures **the essence of the task**.
> This enables real **task arithmetic**:
> - **add** two vectors to combine two skills;
> - **subtract** a vector to **remove** a capability (facial recognition, biases…).

> ✅ It works best for models **finetuned from the same base**.

**b) SLERP (Spherical Linear Interpolation)**

> 🌍 **Analogy**: each vector is **a city on a globe**. Draw the **shortest path** between them along the sphere's surface. The merged model is **a point on that path**.
> - factor 0.5: right in the middle;
> - factor < 0.5: closer to the first model.

> ⚠️ SLERP only merges **two vectors at a time**. For three models, merge A and B, then merge the result with C.

**c) Pruning redundant parameters**

> 💡 During finetuning, most adjustments are **tiny and useless**. Keeping only **20%** of the task vector gives performance comparable to 100%.
> These redundant parameters don't hurt a model alone, but they **interfere** when merging.

**TIES** and **DARE** **prune** redundant parameters **before** merging, which clearly improves the result. This matters more the more models you merge.

---

### 🧱 Approach 2 — Layer stacking

Take **layers from different models** and **stack** them. Also called *passthrough* or *frankenmerging*.

> ⚠️ The resulting model usually needs **further finetuning**.

**Examples:**

> 🐉 **Goliath-120B**: merged from two finetuned Llama 2-70B models, taking 72 of the 80 layers from each.

> 🧠 **Building an MoE (mixture of experts)**: duplicate some layers of a pre-trained model, add a **router**, then train. This can **beat an MoE trained from scratch**.
> Together AI combined **six weaker open-source models** into a *Mixture-of-Agents* comparable to GPT-4o on some benchmarks.

> 📈 **Model upscaling**: getting a bigger model without starting from scratch.
> **SOLAR 10.7B**, from a 7B model with 32 layers:
> 1. copy the model;
> 2. sum 16 layers and stack the rest, giving 32 × 2 − 16 = **48 layers**;
> 3. train the result.

---

### 🔗 Approach 3 — Concatenation

**Put the parameters end to end.** Two LoRA adapters of ranks r1 and r2 give an adapter of rank **r1 + r2**.

> ❌ **Not recommended**: it does **not** reduce memory compared to separate models, and the performance gain rarely justifies the extra parameters.

> 💡 You can **mix** approaches: sum some layers, stack others.

---

# Part 6 — Finetuning Tactics

> 💡 The context around finetuning is complex (whether to do it, data, maintenance), but **the operation itself is fairly simple**. Three choices to make: **base model**, **method** and **framework**.

## 6.1 Choosing a base model

> ✅ **At the start of a project**: begin with the **most powerful model** you can afford. If it fails, weaker ones will do worse. If it succeeds, it becomes the **benchmark** for testing cheaper models.

**Two typical paths (OpenAI's guide):**

**🪜 The progression path**
1. Test your **code** with the cheapest, fastest model.
2. Test your **data** with a mid-tier model (if the loss doesn't drop with more data, something's wrong).
3. Push performance with the **best** model.
4. Train **all** models to map the price/performance frontier, then pick one.

**⚗️ The distillation path**
1. Small dataset + **strongest model**: train the best model you can.
2. Use that model to **generate more data**.
3. Train a **cheaper model** on that data.

## 6.2 Choosing a method

| Criterion | Recommendation |
|---|---|
| You're just starting | Begin with **LoRA**, try full finetuning later |
| Little data (a few hundred examples) | **LoRA**: full finetuning may not do better |
| Lots of data (thousands or more) | Full finetuning becomes an option |
| Many models to serve | **LoRA**: one base model, many adapters |

## 6.3 Choosing a framework

| Option | ✅ | ❌ |
|---|---|---|
| **Finetuning API** (upload data, get a model back) | Quick and easy | Limited base models, few knobs |
| **Frameworks**: LLaMA-Factory, unsloth, PEFT, Axolotl, LitGPT | Flexible, many methods | You provide the compute |
| **Official training code** from the model's GitHub | Full finetuning possible | More technical |
| **Distributed training**: DeepSpeed, PyTorch Distributed, ColossalAI | Multiple machines | Complexity |

> 💡 For adapters only, a **mid-tier GPU** is often enough.

---

## 6.4 Key hyperparameters

### 📏 Learning rate

> 🚶 **Analogy**: it's the **step size** toward the goal.
> - too small: it takes forever to get there;
> - too big: you **overshoot** the goal and the model never converges.

- No universal value: try between **1e-7 and 1e-3**.
- Common trick: take the learning rate from the end of pre-training and multiply it by **0.1–1**.

**Reading the loss curve:**

| Curve | Diagnosis |
|---|---|
| 📈📉 Fluctuates a lot | Rate **too high** |
| ➖ Stable but drops very slowly | Rate **too low** |

> ✅ Raise the rate **as long as the curve stays stable**.
> 💡 **Learning rate schedules** vary the rate: high at the start, low at the end.

### 📦 Batch size

Number of examples processed per weight update.

| Batch too small (< 8) | Larger batch |
|---|---|
| ❌ **Unstable** training | ✅ More stable updates, faster training |
| | ❌ More **memory** |

> 💡 **Not enough memory for large batches?** **Gradient accumulation** means accumulating gradients over several small batches, then updating once.

### 🔁 Number of epochs

An epoch is **one full pass** over the training data.

| Dataset size | Typical epochs |
|---|---|
| Millions of examples | 1–2 |
| Thousands of examples | 4–10 |

**Compare training loss and validation loss:**

| Training loss | Validation loss | Diagnosis |
|---|---|---|
| ↘️ drops | ↘️ drops | More epochs (and data) would help |
| ↘️ drops | ↗️ **rises** | ⚠️ **Overfitting**: reduce epochs |

### ⚖️ Prompt loss weight

In instruction finetuning, each example has a **prompt** and a **response**.

> 💡 At inference, the user provides the prompt; the model only generates the response. So **response** tokens should count **more** in learning.

- **100%**: the model learns as much from the prompt as from the response.
- **0%**: it learns only from the response.
- **Default: 10%**, so it learns mostly from responses.

---

# 🎓 Key Takeaways

**On the decision**
- Finetuning changes the model's **weights**. It's mainly for **form** (formats, styles), not **facts**.
- **Always start with prompting**, then RAG. Finetuning comes **after**, for **behavior** problems.
- Diagnosis: **information → RAG**, **behavior → finetuning**. And you can combine both.
- Be wary of the "my domain needs a specialized model" reflex (see **BloombergGPT vs. GPT-4**).
- Finetuning has **hidden** costs: data, skills, serving, **maintenance**.

**On memory**
- Inference memory ≈ **N × M × 1.2**.
- In training, each trainable parameter adds **gradient + optimizer states** (×3 with Adam).
- **Quantization** is the simplest lever. Watch your formats (**FP16 ≠ BF16**).

**On techniques**
- **PEFT**: few trainable parameters for performance close to full finetuning.
- **LoRA** dominates: low-rank factorization, **no added latency**, **modular** (multi-LoRA).
- **QLoRA**: a 65B model can be finetuned on a single 48 GB GPU.
- **Model merging** combines several models (summing, stacking, concatenation), especially for multi-task and on-device use.

**In practice**
- Base model: **progression** or **distillation** path.
- Key hyperparameters: **learning rate**, **batch size**, **epochs**, **prompt loss weight**. Read your **loss curves**.

> ➡️ **Next up**: as many practitioners say, *"finetuning is easy; getting the data is hard"*. Chapter 8 covers **data**.
