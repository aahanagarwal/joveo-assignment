from scout.models import Posting
from scout.salary import annual_salary, drop_outliers, infer_period, quartiles
from scout.skills import canonical, count_skills, lexicon_skills
from scout.nodes import is_relevant_title


def test_skill_variants_merge_and_count_once_per_posting():
    counts = count_skills({"a": ["Postgres", "PostgreSQL", "postgres"], "b": ["postgresql"], "c": ["MS Excel", "Excel"]})
    assert counts["PostgreSQL"] == 2 and counts["Excel"] == 1
    assert canonical("React.js") == "React" and canonical("k8s") == "Kubernetes"


def test_lexicon_fallback():
    assert {"PostgreSQL", "Python", "SQL"} <= set(lexicon_skills("Python, SQL and Postgres required"))
    assert "R" not in lexicon_skills("We are a remote team")  # short ambiguous tokens excluded


def test_salary_periods_and_prediction():
    p = Posting(id="1", title="x", salary_min=40, salary_max=50, description="$45 per hour")
    assert annual_salary(p, "USD") == (45 * 2080, "hourly")
    assert infer_period(50_000, "INR") == "monthly" and infer_period(900_000, "INR") == "annual"
    assert annual_salary(Posting(id="2", title="x", salary_min=1, salary_is_predicted=True), "USD") is None
    assert annual_salary(Posting(id="3", title="x"), "USD") is None


def test_quartiles_and_outliers():
    assert quartiles([1, 2, 3, 4, 5]) == (2, 3, 4)
    assert 10_000_000 not in drop_outliers([100, 110, 120, 130, 140, 10_000_000])


def test_relevance_filter():
    assert is_relevant_title("Senior Data Analyst", ["Data Analyst"])
    assert is_relevant_title("Data Analytics Specialist", ["Data Analyst"])
    assert is_relevant_title("Sr. SW Engineer (Full Stack)", ["Software Engineer"])
    assert not is_relevant_title("Business Development Executive", ["Data Analyst"])
