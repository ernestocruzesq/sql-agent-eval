# SQL agent with an evaluation suite

Ask a company database a question in plain English. A LangGraph agent finds the right tables, writes the SQL, checks it, runs it as a read-only user and explains the result. A test suite then **measures how often it is right**, which is the part most text-to-SQL demos leave out.

```text
$ python -m sql_agent "Which sales territory had the highest revenue in 2024, and how much was it?"

The Southwest sales territory had the highest revenue in 2024 at $9,121,931.65.
```

> **Status: work in progress.** The agent, safety layers and first 20 evaluation questions work. An API, a chat page, a larger question set and an Azure deployment are next.

## Results so far

20 questions on Microsoft's AdventureWorks database (64 readable tables), run on a MacBook Pro (M1 Pro, 16 GB) with free local models:

| Metric | Gemma 2 2B | Gemma 2 9B |
| --- | --- | --- |
| **Correct answers** | 10/20 (50%) | **18/20 (90%)** |
| Lookups | 4/4 | 4/4 |
| Joins | 0/5 | 5/5 |
| Aggregations | 1/5 | 3/5 |
| Dates | 2/3 | 3/3 |
| Requests it must refuse | 3/3 | 3/3 |
| Median response | 2.9 s | 8.3 s |

**What the evaluation found**

- **Wrong tables cause confident wrong answers.** With keyword search alone, the search missed a needed table in 2 of 17 questions. The 9B model still answered both, with an invented join. Searching the business notes as well raised table recall from 15/17 to 17/17, and 9B went from 17 to 18 correct. 2B went from 11 to 10.
- **The 2B model refuses too much.** It turns down 10 of 17 valid questions, so its 3/3 on refusals says little.
- **What 9B still gets wrong:** it skips the product table in a four-table join, and returns one row per customer instead of counting the customers.

**How to read these numbers:** 20 questions is a small set, so a difference of one answer is not meaningful. The search was improved after looking at these same questions, so a separate held-out set is needed for a fair score. AdventureWorks is also a well-known sample that models have probably seen in training, so expect lower accuracy on a private database.

## How it works

```mermaid
flowchart LR
    Q[Question] --> T[Find tables]
    T --> W{LLM: write SQL}
    W -->|not answerable| R[Refuse]
    W --> C[Check SQL]
    C -->|error| W
    C --> D[(Run, read-only)]
    D -->|error| W
    D --> A{LLM: explain result}
```

- **Find tables:** BM25 keyword search over table and column descriptions, plus tables named in the matching [business notes](sql_agent/business_notes.md) and tables needed to join the results. Prompts stay near 1,000 tokens.
- **Retry with the error:** if the check or the database rejects a query, the model sees the error and gets at most two more tries.
- **Two providers:** Ollama (local) or Azure OpenAI, chosen in `.env`. The Azure option is written but not yet tested.

### Safety: three independent layers

1. **Prompt:** the model is told to refuse changes, passwords and card data.
2. **SQL check** ([guard.py](sql_agent/guard.py)): the query is parsed, and only a single `SELECT` on known tables gets through. System functions are blocked and results are capped at 200 rows.
3. **Database user** ([20-readonly.sh](db/init/20-readonly.sh)): no write permission, no access to passwords, cards or personal employee data, and a 10-second limit per query.

### Scoring

The agent's **rows** are compared with those of a hand-written reference query, because different SQL can be equally right. Row order counts only when the question asks for a ranking. Extra columns and rounding are ignored.

## Run it

Needs Docker, Python 3.11+ and [Ollama](https://ollama.com).

```bash
docker compose up -d --build --wait     # first build takes a few minutes
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env
ollama pull gemma2:9b

python -m sql_agent "Which 5 products sold the most units?"
```

```bash
pytest -q                                          # no model needed
python -m evals.run --model gemma2:9b              # full evaluation
python -m evals.run --model gemma2:9b --plain-search   # without the business notes
python -m evals.run --only refuse                  # one question type
```

The passwords in `docker-compose.yml` are for this local sample database only. It accepts connections only from your own computer.

## Next steps

- [ ] 60+ questions with a held-out set and more prompt-injection attacks
- [ ] FastAPI service and chat page
- [ ] Compare Azure OpenAI models on accuracy, speed and cost, and keyword search with vector search
- [ ] Deploy to Azure Container Apps with Terraform

## Credits

Data: Microsoft [AdventureWorks](https://github.com/microsoft/sql-server-samples), converted with [AdventureWorks-for-Postgres](https://github.com/lorint/AdventureWorks-for-Postgres) by Lorin Thwaits (MIT). Code: [MIT](LICENSE).
