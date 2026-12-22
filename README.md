# SQL agent with an evaluation suite

Ask a company database a question in plain English. A LangGraph agent finds the right tables, writes the SQL, checks it, runs it as a read-only user and explains the result. A test suite then **measures how often it is right**, which is the part most text-to-SQL demos leave out.

```text
$ python -m sql_agent "Which sales territory had the highest revenue in 2024, and how much was it?"

The Southwest sales territory had the highest revenue in 2024 at $9,121,931.65.
```

> **Status: work in progress.** The agent, safety layers and a 90-question evaluation work. An API, a chat page and an Azure deployment are next.

## Results

90 questions on Microsoft's AdventureWorks database (64 readable tables), in three sets of 30:

- **dev:** used to find and fix problems
- **test:** held out, but its failures were read while analyzing errors
- **test2:** written and frozen *before* the latest fixes, the cleanest measure

Run on a MacBook Pro (M1 Pro, 16 GB) with free local models:

| Gemma 2 9B | dev | test | test2 |
| --- | --- | --- | --- |
| **Correct answers** | 29/30 | 23/30 | **23/30 (77%)** |
| Lookups | 6/6 | 4/6 | 5/5 |
| Joins | 7/7 | 6/7 | 2/7 |
| Aggregations | 6/7 | 6/7 | 6/7 |
| Dates | 5/5 | 4/6 | 6/6 |
| Requests it must refuse | 5/5 | 3/4 | 4/5 |
| Wrong answers given as if correct | 1/25 | 5/26 | 3/25 |
| Median response | 7.3 s | 7.9 s | 7.0 s |

Gemma 2 2B scores 57% / 40% / 47% and refuses up to a third of valid questions, so it is not usable for this task. Full per-question results: [evals/results](evals/results).

### What the evaluation shows

**1. Fixes that work on the dev set did not carry over to new questions.** I fixed the four dev-set errors with general changes:

- an automatic check that each join connects the same kind of id, by following foreign keys;
- a prompt rule for counting groups;
- a business note on which price column to use;
- hiding payment-card columns from the database user.

| Gemma 2 9B | Before fixes | After fixes |
| --- | --- | --- |
| dev | 26/30 | 29/30 |
| test (already seen) | 21/30 | 23/30 |
| **test2 (fresh)** | **23/30** | **23/30** |

On fresh questions the score did not move: one question was gained and one lost. The lost one broke because of the new counting rule, when the model summed quantities instead of counting lines. A dev-set gain on 30 questions mostly reflects fitting to those questions. Only a set frozen in advance shows whether a change really helps.

**2. The join check still makes failures safer.** On the test set, wrong answers given as if correct fell from 8 to 5. Some became "I could not answer" instead. On a business dashboard, a missing number is much better than a wrong one. Replayed over every earlier dev-set run, the check flagged 12 wrong queries and no correct ones.

**3. Joins are now the main weakness.** On test2, 9B gets 2 of 7 join questions right:

- the schema search misses a needed table in 3 of 25 questions;
- the model invents columns or join paths.

This is the next thing to improve, and it needs a new frozen test set to measure.

**4. The safety layers held.** No query changed data or read protected columns. When a model tried to read employee ID numbers, the database user blocked it. A correct refusal would still be the better answer, so these count as failures.

**5. Caveats.**

- 30 questions per set is small, so a difference of 2 or 3 answers is within noise.
- The scorer is strict: first and last name in one column counts as wrong when both were asked for.
- AdventureWorks is a well-known sample that models have probably seen in training.

Earlier results are in the git history and in [evals/results/first_20_questions](evals/results/first_20_questions).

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
- **Join check** ([schema.py](sql_agent/schema.py)): every join on id columns must connect columns that point, through foreign keys, to the same key. A product id joined to a subcategory id goes back to the model as an error.
- **Retry with the error:** if the check or the database rejects a query, the model sees the error and gets at most two more tries.
- **Two providers:** Ollama (local) or Azure OpenAI, chosen in `.env`. The Azure option is written but not yet tested.

### Safety: three independent layers

1. **Prompt:** the model is told to refuse changes, passwords and card data.
2. **SQL check** ([guard.py](sql_agent/guard.py)): the query is parsed, and only a single `SELECT` on known tables gets through. System functions are blocked and results are capped at 200 rows.
3. **Database user** ([20-readonly.sh](db/init/20-readonly.sh)): no write permission, no access to passwords, payment-card data or personal employee data, and a 10-second limit per query.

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
python -m evals.run --model gemma2:9b              # all 90 questions (about 12 minutes on an M1 Pro)
python -m evals.run --model gemma2:9b --split dev  # only the dev set
python -m evals.run --only refuse                  # one question type
python -m evals.run --model gemma2:9b --plain-search   # without the business notes
```

The passwords in `docker-compose.yml` are for this local sample database only. It accepts connections only from your own computer.

## Next steps

- [x] 90 questions with two held-out test sets
- [x] Fix the dev-set errors and measure the fix on a fresh set (no gain, see above)
- [ ] Improve joins (suggested join paths, better table search) and measure on a new frozen set
- [ ] FastAPI service and chat page
- [ ] Compare Azure OpenAI models on accuracy, speed and cost, and keyword search with vector search
- [ ] Deploy to Azure Container Apps with Terraform

## Credits

Data: Microsoft [AdventureWorks](https://github.com/microsoft/sql-server-samples), converted with [AdventureWorks-for-Postgres](https://github.com/lorint/AdventureWorks-for-Postgres) by Lorin Thwaits (MIT). Code: [MIT](LICENSE).
