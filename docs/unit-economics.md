### Unit Economics Analysis: 5-Turn Course Setup Session

To evaluate the operational efficiency and scalability of the course-setup agent, we traced a complete 5-turn user session from initial syllabus ingestion through post-setup adjustments. The baseline scenario models a 2-page course syllabus (5,000 characters, or 1,500 tokens) containing 9 distinct course deadlines, using the system baselines and pricing documented in `readiness.md`.

Across a full 5-turn session, the system executes **11 LLM calls**, processes **34,500 input tokens** and **3,400 output tokens**, and triggers **44 external provider API calls**. Currently, the application runs on the Gemini free tier alongside free-tier infrastructure, keeping direct variable cost at **$0.00 per session**. To project real-world unit economics beyond free-tier rate limits, the cost analysis below models our **At-Scale Spend**—pricing all API usage on paid production tiers while remaining on Neon Postgres's free tier.

---

### 1. End-to-End Session Trace

The workload follows a multi-turn pattern where input token volume compounds as conversation history and tool outputs accumulate, while external write operations remain gated behind explicit user approval:

* **Turn 1 — Syllabus Ingestion:** The user initiates course setup. The agent lists available cloud files, downloads and reads the 2-page syllabus, and asks a clarifying question to resolve ambiguities before drafting a plan. This consumes **3 model calls** (8,000 input tokens; 600 output tokens) and **2 Dropbox API calls** (list and download).
* **Turn 2 — Proposal Generation:** After the user answers, the agent invokes `propose_changes` to generate a structured change set. Accounting for 1 schema or validation retry, this phase consumes **3 model calls** (11,000 input tokens; 1,400 output tokens) and interacts exclusively with the internal database, keeping external integrations untouched until approval.
* **Turn 3 — Approval & Execution:** Upon user approval, the backend deterministically executes the change set—creating 9 calendar events, 9 Trello cards, and 1 reference document—and performs read-back verification on each item before summarizing the outcome. This requires **1 model call** (3,500 input tokens; 400 output tokens) alongside **38 external API calls**: 18 to Google Calendar (9 creates, 9 reads), 18 to Trello (9 creates, 9 reads), and 2 to Dropbox (1 upload, 1 read).
* **Turn 4 — Follow-Up Workload Query:** The user asks for a summary of upcoming work and packed dates across their schedule. The agent inspects current state via **2 model calls** (6,000 input tokens; 500 output tokens) and **2 external read calls** across Google Calendar and Trello.
* **Turn 5 — Post-Setup Adjustment:** The user requests a minor tweak, such as adding a start-early task card or shifting an event. The agent proposes the edit, receives approval, and executes the update, consuming **2 model calls** (6,000 input tokens; 500 output tokens) and **2 external API calls** (1 write and 1 read-back verification).

*(Assumptions: Base system prompt and tool schemas account for 1,500 input tokens per call, with conversation history growing across turns; 9 course deadlines per syllabus as defined in `readiness.md`.)*

| Turn | User Action & Agent Behavior | Model Calls | Input Tokens | Output Tokens | External API Calls |
| --- | --- | --- | --- | --- | --- |
| **1. Syllabus ingestion** | User asks to set up course; agent lists files, reads 2-page syllabus, asks a clarifying question | 3 | 8,000 | 600 | Dropbox: 2 (list, download) |
| **2. Proposal generation** | User answers; agent calls `propose_changes` (1 schema/validation retry) and presents proposal | 3 | 11,000 | 1,400 | 0 (DB only) |
| **3. Approval & execution** | User approves; API executes 9 deadlines + 1 reference doc, reads each back; agent summarizes | 1 | 3,500 | 400 | **Calendar:** 18 (9 create + 9 read)<br>

<br>**Trello:** 18 (9 create + 9 read)<br>

<br>**Dropbox:** 2 (upload + read) |
| **4. Follow-up query** | User asks for upcoming-work summary / packed dates across Calendar & Trello | 2 | 6,000 | 500 | Calendar / Trello: 2 reads |
| **5. Adjustment** | User asks to add/tweak 1 start-early card or event; agent proposes, user approves, API executes | 2 | 6,000 | 500 | Trello / Calendar: 2 (1 write + 1 read) |
| **Total** | **5-turn conversation** | **11 calls** | **34,500** | **3,400** | **44 provider calls** |

---

### 2. Cost Breakdown: Current vs. At-Scale Spend

Today, our deployment incurs **zero dollars in variable cost** because it operates on the Gemini free tier. In the **At-Scale Spend** scenario below, we evaluate the cost of paying for all API calls (moving Gemini to paid per-token billing alongside production usage of Google Calendar, Trello, and Dropbox) while remaining on Neon Postgres's free tier and Cloud Run's free allowance.

Because Google Calendar, Trello, and Dropbox do not charge per-call API fees even in production—instead enforcing per-user or per-token rate quotas—their marginal API cost remains **$0.00000** at scale.

| Component | Usage per Session | Unit Price (At-Scale) | Current Spend (Free Tier) | At-Scale Spend |
| --- | --- | --- | --- | --- |
| **Gemini 3.5 Flash-Lite (Input)** | 34,500 tokens | $0.10 / 1M tokens | $0.00000 | **$0.00345** |
| **Gemini 3.5 Flash-Lite (Output)** | 3,400 tokens | $0.40 / 1M tokens | $0.00000 | **$0.00136** |
| **Google Calendar API** | 20 calls | $0.00 (quota: 600 calls/min/user) | $0.00000 | **$0.00000** |
| **Trello API** | 20 calls | $0.00 (quota: 100 calls/10s/token) | $0.00000 | **$0.00000** |
| **Dropbox API** | 4 calls | $0.00 (per-user OAuth) | $0.00000 | **$0.00000** |
| **Neon Postgres & Cloud Run** | 80 DB ops, 45s compute | Free tier (100 CU-hrs/mo; Cloud Run free allowance) | $0.00000 | **$0.00000** |
| **Total per 5-Turn Session** |  |  | **$0.00000** | **$0.00481** |

---

### 3. Key Takeaways for Unit Economics

* **Current Free-Tier Operations Are Quota-Bound, Not Cost-Bound:** Operating on the Gemini free tier keeps our current launch cost at **$0.00**, but throughput is strictly capped at **15 calls/minute** and **500 calls/day** per project. At 11 model calls per session, this limits capacity to **45 five-turn sessions per day**.
* **At-Scale Spend Is Driven 100% by LLM Inference:** Once we outgrow free-tier rate limits and move to paid API tiers, total variable cost is **$0.00481 per 5-turn session** (**$0.48 per 100 sessions**). Because Google Calendar, Trello, and Dropbox remain free under quota limits and Neon Postgres stays on its free tier, Gemini accounts for 100% of direct variable spend. Compared against a modest student subscription price of **$2.00/month**, a user would need to run over **415 full course-setup sessions per month** to exceed their subscription revenue in inference costs.
* **Input Token Accumulation Is the Primary Cost Driver:** Input tokens account for **71.7%** ($0.00345 of $0.00481) of At-Scale Spend, driven by re-sending system prompts, tool schemas, and growing conversation history across turns and retries. Enforcing the **20,000-character syllabus cap** and tightening structured validation to eliminate `propose_changes` retries are the highest-leverage engineering controls for keeping At-Scale Spend low.
