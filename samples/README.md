# Sample runs

Both were produced with live Groq and Adzuna calls by the CLI:

| Folder | Request | What it shows |
|---|---|---|
| `clear_data_analyst_bangalore/` | `Data Analyst, Bangalore` | A clear request that goes straight through, with no clarifying pause (plan auto-approved) |
| `ambiguous_engineer_texas/` | `Engineer, Texas` | The clarifying pause: the agent asks which kind of engineer and whether to cover all of Texas, resumes with "Software engineer" and "Austin", then pauses again for plan review |

Each folder contains:
- `brief.json`: the `MarketBrief` Pydantic model, including `stats.facts`, the computed facts every insight cites
- `brief.md`: the same brief as readable Markdown
- `transcript.md`: the questions asked, the answers given, the plan review, and the full node trace

To reproduce:
```bash
python -m scout.cli "Data Analyst, Bangalore" --auto-approve --out samples/clear_data_analyst_bangalore
python -m scout.cli "Engineer, Texas" --answers "Software engineer|Austin" --out samples/ambiguous_engineer_texas < /dev/null
```
