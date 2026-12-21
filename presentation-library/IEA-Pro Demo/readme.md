# IEA-Pro Demo — Presentation Context

This directory is a prepared presentation library based on `IEA-Pro.pptx`. It supports a portfolio briefing and focused demonstrations for the three projects with risks called out in the source deck. The remaining projects stay at summary level and do not have individual chart packages.

## How to use this package

1. Start with `story_group: iea_portfolio_overview` for the KPI status matrix followed by the portfolio watch items.
2. Use `knowledge_graph.json` to retrieve the relevant story group and related evidence.
3. Load each selected `finding_*` directory atomically. The Markdown, Plotly charts, source CSV tables, and `presentation.json` belong together.
4. Follow the item order and width in `presentation.json`. Source CSV files support auditability and should not replace the authored chart in the canvas.

## Demo scope

- Portfolio overview: 20 monitored projects across Digital, Analog, and Automotive.
- Digital ITC1: Final Test yield and test-time risks.
- Analog ITC2: Wafer Sort yield variation and PCM correlation.
- Automotive ITC3: RMA signature and wafer-location pattern.

## Default demo route

1. Retrieve `story_group: iea_portfolio_overview` and present Finding 1 (KPI status) followed by Finding 2 (the three watch items).
2. On request, retrieve one focused chapter: `iea_itc1_yield`, `iea_itc1_test_time`, `iea_itc2_pcm`, or `iea_itc3_rma`.
3. Retrieve `story_group: iea_actions` only when the audience asks what to do next.

## Exhaustive project walkthroughs

Treat requests to walk through a whole named project, cover everything in it, or show all of its findings or charts as exhaustive rather than focused. Use `knowledge_graph.json` to enumerate every story group and finding whose path belongs to that project. Retrieve all of those groups, preserve their `story_order`, give every finding its own guided-story segment, and include every item from each finding's `presentation.json` in the authored order and span. Do not defer an in-scope chapter, finding, or chart to `suggestedNext`.

A request for a specific risk, cause, finding, or chapter remains focused and should retrieve only the relevant group and related evidence.

The project-detail charts use illustrative demo data constrained by the values and relationships stated in the source deck. Each Plotly file links to its sibling CSV through `layout.meta.source_file` and `layout.meta.source_table`.
