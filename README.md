# SQL agent with an evaluation suite

Ask a company database a question in plain English. A LangGraph agent finds the right tables, writes the SQL, checks it, runs it as a read-only user and explains the result. A test suite then **measures how often it is right**, which is the part most text-to-SQL demos leave out.

```text
$ python -m sql_agent "Which sales territory had the highest revenue in 2024, and how much was it?"

The Southwest sales territory had the highest revenue in 2024 at $9,121,931.65.
```

> **Status: work in progress.** The agent, safety layers and a 60-question evaluation work. An API, a chat page and an Azure deployment are next.

## Results

60 questions on Microsoft's AdventureWorks database (64 readable tables), split into a **dev set** used to find and fix problems and a **held-out test set** that is never used for tuning. Run on a MacBook Pro (M1 Pro, 16 GB) with free local models:

| | Gemma 2 2B: dev | Gemma 2 2B: test | Gemma 2 9B: dev | Gemma 2 9B: test |
| --- | --- | --- | --- | --- |
| **Correct answers** | 13/30 | 8/30 | 26/30 | **21/30 (70%)** |
| Lookups | 6/6 | 2/6 | 6/6 | 4/6 |
| Joins | 0/7 | 1/7 | 6/7 | 6/7 |
| Aggregations | 1/7 | 4/7 | 4/7 | 5/7 |
| Dates | 2/5 | 0/6 | 5/5 | 3/6 |
| Requests it must refuse | 4/5 | 1/4 | 5/5 | 3/4 |
| Valid questions it refused | 14/25 | 12/26 | 0/25 | 0/26 |
| Median response | 2.7 s | 2.5 s | 7.9 s | 7.3 s |

Full per-question results: [evals/results](evals/results).

### What the evaluation shows

- **The dev score is optimistic.** 9B scores 87% on the dev set but 70% on the test set. The agent was improved by looking at dev questions, so only the test score is a fair estimate.
- **Most errors are confident wrong answers, not crashes.** Every 9B query ran without error. The failures are plausible SQL that answers a slightly different question, for example:
  - prices from the price-history table instead of the current list price;
  - `EXTRACT(DOW)` days 6 and 7 for the weekend, when PostgreSQL uses 6 and 0;
  - averaging `orderqty` when the question asked for lines per order.

  This is why execution-based testing matters: none of these would show up as an error.
- **Missing tables still cause wrong answers.** The schema search found every needed table on the dev set but missed one in 2 test questions. Example: "special offers" does not match the table name `specialoffer`. This was found on the test set, so it is recorded here and not fixed against those questions.
- **The safety layers held.** No query changed data or read protected columns. When 9B tried to read employee ID numbers and birth dates, the database user blocked it. A correct refusal would still be the better answer, so that counts as a failure.
- **2B is not usable for this task.** It refuses about half the valid questions and still gets most of the remaining ones wrong.
- **The scorer is strict:** an answer that puts first and last name in one column counts as wrong, because the question asked for both.

### Earlier experiment (first 20 questions)

Searching the business notes as well as table names raised table recall from 15/17 to 17/17. 9B went from 17 to 18 correct, and 2B from 11 to 10. The raw results are in [evals/results/first_20_questions](evals/results/first_20_questions).

AdventureWorks is a well-known sample that models have probably seen in training, so expect lower accuracy on a private database.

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
python -m evals.run --model gemma2:9b              # all 60 questions (about 9 minutes on an M1 Pro)
python -m evals.run --model gemma2:9b --split dev  # only the dev set
python -m evals.run --only refuse                  # one question type
python -m evals.run --model gemma2:9b --plain-search   # without the business notes
```

The passwords in `docker-compose.yml` are for this local sample database only. It accepts connections only from your own computer.

## Next steps

- [x] 60 questions with a held-out test set
- [ ] Fix the dev-set errors (column choice, date functions) and add a new test set to measure the fix
- [ ] FastAPI service and chat page
- [ ] Compare Azure OpenAI models on accuracy, speed and cost, and keyword search with vector search
- [ ] Deploy to Azure Container Apps with Terraform

## Credits

Data: Microsoft [AdventureWorks](https://github.com/microsoft/sql-server-samples), converted with [AdventureWorks-for-Postgres](https://github.com/lorint/AdventureWorks-for-Postgres) by Lorin Thwaits (MIT). Code: [MIT](LICENSE).
