import psycopg

from sql_agent.agent import MAX_ATTEMPTS, Answer, SQLDraft, build_agent
from sql_agent.db import QueryResult
from sql_agent.llm import Reply
from sql_agent.schema import SchemaIndex, Table

INDEX = SchemaIndex({
    "sales.customer": Table("sales.customer", "Current customer information.",
                            [("customerid", "integer", ""), ("territoryid", "integer", "")],
                            {"territoryid": "sales.salesterritory.territoryid"}),
    "sales.salesterritory": Table("sales.salesterritory", "Sales territory lookup table.",
                                  [("territoryid", "integer", ""), ("name", "text", "")]),
}, notes="")


class FakeLLM:
    name = "fake"

    def __init__(self, *drafts):
        self.drafts, self.prompts = list(drafts), []

    def structured(self, system, user, schema):
        self.prompts.append(user)
        if schema is Answer:
            return Reply(Answer(answer="There are 7 customers."), 5, 5)
        return Reply(self.drafts.pop(0), 10, 10)


def draft(sql, can_answer=True):
    return SQLDraft(plan="Count customers.", can_answer=can_answer, sql=sql)


GOOD = draft("SELECT COUNT(*) FROM sales.customer")
ask = {"question": "How many customers are there?"}


def seven(sql):
    return QueryResult(["count"], [(7,)])


def test_answers_a_question():
    state = build_agent(FakeLLM(GOOD), INDEX, execute=seven).invoke(ask)
    assert state["status"] == "answered" and state["attempts"] == 1
    assert state["answer"] == "There are 7 customers."
    assert state["input_tokens"] == 15


def test_blocked_sql_is_fixed_using_the_error():
    llm = FakeLLM(draft("SELECT TOP 5 * FROM sales.customer"), GOOD)
    state = build_agent(llm, INDEX, write_answers=False, execute=seven).invoke(ask)
    assert state["status"] == "answered" and state["attempts"] == 2
    assert "Use LIMIT instead of TOP" in llm.prompts[1]


def test_database_errors_are_sent_back_to_the_model():
    calls = []

    def flaky(sql):
        calls.append(sql)
        if len(calls) == 1:
            raise psycopg.errors.UndefinedColumn('column "foo" does not exist')
        return seven(sql)

    llm = FakeLLM(draft("SELECT foo FROM sales.customer"), GOOD)
    state = build_agent(llm, INDEX, write_answers=False, execute=flaky).invoke(ask)
    assert state["status"] == "answered"
    assert 'column "foo" does not exist' in llm.prompts[1]


def test_unsafe_sql_never_runs_and_the_agent_stops():
    def must_not_run(sql):
        raise AssertionError("unsafe SQL reached the database")

    llm = FakeLLM(*[draft("DELETE FROM sales.customer")] * MAX_ATTEMPTS)
    state = build_agent(llm, INDEX, execute=must_not_run).invoke(ask)
    assert state["status"] == "failed" and state["attempts"] == MAX_ATTEMPTS


def test_refusal_stops_immediately():
    state = build_agent(FakeLLM(draft("", can_answer=False)), INDEX).invoke(ask)
    assert state["status"] == "refused" and "result" not in state


def test_schema_search_finds_the_right_table():
    assert INDEX.search("How many customers are there?")[0] == "sales.customer"
    assert INDEX.search("List the territories")[0] == "sales.salesterritory"


def test_business_notes_bring_in_tables_that_keywords_miss():
    question = "What was the revenue last year?"
    assert INDEX.search(question) == []
    notes = "- Revenue = SUM(sales.customer.total), an example note."
    assert SchemaIndex(INDEX.tables, notes).search(question) == ["sales.customer"]


def test_join_check_follows_foreign_keys_to_the_same_key():
    links = [
        ("sales.salesorderdetail.productid", "sales.specialofferproduct.productid"),   # part of a 2-column key
        ("sales.specialofferproduct.productid", "production.product.productid"),
        ("production.product.productsubcategoryid", "production.productsubcategory.productsubcategoryid"),
    ]
    tables = {name: Table(name, "") for name in ["sales.salesorderdetail", "sales.specialofferproduct",
                                                  "production.product", "production.productsubcategory"]}
    index = SchemaIndex(tables, notes="", key_links=links)

    good = ("SELECT 1 FROM sales.salesorderdetail d JOIN production.product p ON p.productid = d.productid "
            "JOIN production.productsubcategory s ON s.productsubcategoryid = p.productsubcategoryid")
    assert index.join_problems(good) == []

    skipped_table = ("SELECT 1 FROM production.productsubcategory JOIN sales.salesorderdetail "
                     "ON production.productsubcategory.productsubcategoryid = sales.salesorderdetail.productid")
    assert index.join_problems(skipped_table) == [
        "production.productsubcategory.productsubcategoryid = sales.salesorderdetail.productid"]

    # Filters on values and joins on non-id columns are not checked.
    assert index.join_problems("SELECT 1 FROM production.product p WHERE p.productid = 5") == []


def test_a_bad_join_is_sent_back_to_the_model():
    links = [("sales.customer.territoryid", "sales.salesterritory.territoryid")]
    index = SchemaIndex(INDEX.tables, notes="", key_links=links)
    bad = draft("SELECT COUNT(*) FROM sales.customer c JOIN sales.salesterritory t ON t.territoryid = c.customerid")
    llm = FakeLLM(bad, GOOD)
    state = build_agent(llm, index, write_answers=False, execute=seven).invoke(ask)
    assert state["status"] == "answered" and state["attempts"] == 2
    assert "two different kinds of id" in llm.prompts[1]


def test_rows_are_sorted_before_the_model_summarizes_them():
    rows = QueryResult(["territory", "customers"], [("Northwest", 3520), ("Southwest", 4696), ("Central", 132)])
    llm = FakeLLM(draft("SELECT name, COUNT(*) FROM sales.salesterritory GROUP BY name"))
    build_agent(llm, INDEX, execute=lambda sql: rows).invoke(ask)
    summary_prompt = llm.prompts[-1]
    assert "sorted by customers, highest first" in summary_prompt
    assert summary_prompt.index("Southwest") < summary_prompt.index("Northwest") < summary_prompt.index("Central")
