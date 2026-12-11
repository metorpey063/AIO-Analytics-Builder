# Writing a Tableau Next data app (AIO reference)

You write two files of a Tableau Next data app: `src/app.spec.json` (the data layer) and the page
`src/pages/{PAGE}.tsx` (React). Everything else (`app.tsx`, `index.html`, styles) comes from the platform
starter and is left alone. AIO runs every query in your spec against the semantic model before it
publishes, and the server builds and checks the page. Distilled from the platform's data app skills
(`app-shape`, `data-app-data-system`, `data-app-visual-system`) and a verified build.

## 1. `src/app.spec.json`

```json
{
  "specVersion": 1,
  "name": "{APP_NAME}",
  "label": "{APP_LABEL}",
  "data": {
    "queries": [ {"id": "kpi_fcr", "query": {"kind": "semantic", "query": { ... AppSemanticQuery ... }}} ],
    "filters": [ {"filter": {...AppFilter...}, "options": {"options": {"queryId": "opt_region"}}} ],
    "parameters": [],
    "fieldLinks": []
  }
}
```

### AppSemanticQuery

```
{ "sourceName": "<SDM apiName>",          // ALWAYS the semantic model apiName, never the data object
  "fields": [AppField, ...],
  "filters": [AppQueryFilter, ...],         // optional, ANDed
  "sort": [{"alias": "<alias>", "direction": "asc"|"desc"}],   // by alias
  "limit": 10 }                             // only for a top N or an options list
```

AppField: set exactly ONE of `field` / `calculatedFieldApiName` / `calculation`, plus `alias` (undotted).

- Raw column: `{"field": "<DataObject>.<field apiName>", "alias": "region"}` (a dimension), or with
  `"aggregation": "sum"|"avg"|"min"|"max"|"count"` (a measure). Those five are the only aggregations.
- Governed calc (preferred for measures; the model lists them): `{"calculatedFieldApiName": "x_clc", "role": "measure", "alias": "x"}`.
  A governed calc dimension: `"role": "dimension"`. `role` is required.
- Calculation: `{"calculation": "<expression>", "alias": "month"}`. Bracketed refs `[DataObject].[field apiName]`.
  A model-level calc dimension (e.g. `Display_Date`) is referenced bare: `[Display_Date]`.
  - Monthly trend axis: `DATETRUNC('month', [Display_Date])` (use the model's display date when it has one).
  - Before/after a recent window as two measures:
    `AVG(IF [Display_Date] >= DATEADD('month', -3, TODAY()) THEN [Obj].[field] END)` (and `<` for before).
  - A formula that calls SUM/AVG/COUNT/COUNTD/MIN/MAX is a measure without `aggregation`.
  - Multiply a 0-1 rate by 100 in a calculation when it feeds a chart, a label or a table (calculation results
    come back as plain numbers, and governed Percentage calcs often come back unmarked too, so 0.86 would show).

A monthly trend of a `sum` measure dips in the current, partial month: trend it with `avg` instead.

A query with only measures returns one row (a KPI). Measures plus dimensions return one row per group.

### AppQueryFilter (inline on a query) / AppFilter (registered in `data.filters`)

| filterType | operands |
|---|---|
| `in` / `notIn` | `values: [...]` |
| `match` | `value` |
| `comparison` | `operator: "<" "<=" ">" ">="`, `value` |
| `range` | `min?`, `max?` |
| `relativeDate` | `unit: "day"|"week"|"month"|"quarter"|"year"`, `amount` |

On a `soql` query, a true/false field takes `match` with `value: true` (not `in`): the UI API rejects `in` on a Boolean ("field name 'in' that is not defined for input object type 'BooleanOperators'").

A registered filter adds `id` and `sourceName` and attaches to every query on that source by itself:
`{"filter": {"id": "f_region", "sourceName": "<SDM>", "field": "<Obj>.<dim>", "filterType": "in", "values": []},
  "options": {"options": {"queryId": "opt_region"}}}` with an options query
`{"id": "opt_region", "query": {"kind": "semantic", "query": {"sourceName": "<SDM>", "fields": [{"field": "<Obj>.<dim>", "alias": "value"}],
  "sort": [{"alias": "value", "direction": "asc"}], "limit": 1000}}}`. Any other filter key is rejected.

### Governed metric query (headline KPI only)

`{"kind": "metric", "query": {"sourceName": "<SDM>", "metric": "<metric apiName>", "timeGrain": "month"}}`.
No `sort`, no parameters. The value column is named after the metric's calc field, not the metric.
Prefer `semantic` with the governed calc for everything; it is simpler to bind.

## 2. The page `src/pages/{PAGE}.tsx`

Default-export one component named `{PAGE}`. Import ONLY these (named exports, exact paths):

```tsx
import { PageShell } from '@analytics/data-app-ui-kit/components/react/PageShell';
import { AppHeader } from '@analytics/data-app-ui-kit/components/react/connected/AppHeader';
import { FilterPanel } from '@analytics/data-app-ui-kit/components/react/connected/FilterPanel';
import { KpiStrip } from '@analytics/data-app-ui-kit/components/react/KpiStrip';
import { KpiTile } from '@analytics/data-app-ui-kit/components/react/connected/KpiTile';
import { FindingSection } from '@analytics/data-app-ui-kit/components/react/connected/FindingSection';
import { ChartRow } from '@analytics/data-app-ui-kit/components/react/ChartRow';
import { Chart } from '@analytics/data-app-ui-kit/components/react/connected/Chart';
import { DumbbellChart } from '@analytics/data-app-ui-kit/components/react/connected/DumbbellChart';
import { DataTable } from '@analytics/data-app-ui-kit/components/react/connected/DataTable';
import { CaveatBox } from '@analytics/data-app-ui-kit/components/react/CaveatBox';
// Only for the page's own visuals (see "Your own visuals"):
import { useQuery } from '@analytics/data-app-sdk/react';
import { numericCellValue } from '@analytics/data-app-sdk';
import { ChartCard } from '@analytics/data-app-ui-kit/components/react/ChartCard';
import { QueryBoundary } from '@analytics/data-app-ui-kit/components/react/connected/QueryBoundary';
import { Skeleton } from '@analytics/data-app-ui-kit/components/react/Skeleton';
import { useContainerWidth } from '@analytics/data-app-ui-kit/charts/react/useContainerWidth';
```

Components (props are exact; nothing else type-checks, so a wrong prop is a runtime error):

- `PageShell` `header`, `filters`, `children`, `theme?`. `theme={{ name: 'dark', focusStyle: 'glow' }}` is the dark
  presentation look (other names: `light`, `org`, `press`, `grid`; options `density`, `controlCorner`); add
  `accent: '<brand hex>'` for the company color. `AppHeader` `title`.
- `FilterPanel` `filters={[{kind: 'dimension' as const, filterId, label, optionsId, multiple: true}]}`;
  each `filterId` / `optionsId` must exist in the spec.
- `KpiStrip` holds 2–5 `KpiTile`s, the primary KPI first. `KpiTile` `queryId` (a one-row query), `label`,
  `trendQueryId` (a monthly query of the same measure, ascending), `trendPoints` (how many months the spark and its
  delta pill cover; 4 = this month vs 3 months back, default 12), `sparkGoodDirection="down"` for lower-is-better,
  `accent` (a 4px stripe on the tile; use it on the primary KPI), `insight` (a sentence shown on hover: what moved and
  where), `entryIndex`, `format` (a function from the value to its text). Currency and percent values format
  themselves only when the result marks them, and a Percentage calc often comes back unmarked (it then shows 0.86),
  so give every 0-1 rate tile ``format={(v) => `${(v * 100).toFixed(1)}%`}``; AIO's check flags one without it. The delta pill compares
  the first and last trend points, so leave the partial current month out of a Sum measure's trend query.
  A Sum measure's one-row tile query covers one bounded period (the last full month, to match its trend), never
  all time: an all-time sum reads 2.8M under a headline that says 140K a month.
- Legends and series names show the field's own label: a governed calc (`calculatedFieldApiName`) shows its model
  label, but a `calculation` shows its raw alias (`cross_pct`, `before_depth`). Where a chart has a legend (dual
  axis, multiLine, dumbbell), build both measures from governed calcs when the model has them, and say in the
  section's `text` what each series is.
- `FindingSection` `finding` (slug), `region` (`"hero"` | `"row"` | `"detail"`), `arrangement`
  (`"stacked"` | `"pair"` inside a ChartRow | `"right"` | `"band"`), `form` (a word: `"multi-line"`,
  `"dumbbell"`, `"bar"`, `"heatmap"`, `"table"`), `lead` (exactly one, the first section), `headline`
  (the claim with its numbers), `text` (one line), `aside` (e.g. a `CaveatBox`), children = the chart.
  Charts inside a FindingSection take no `title`.
- `ChartRow ratio={[1, 1]}` holds two `FindingSection arrangement="pair"`.
- `Chart` `queryId`, `archetype`, `dimension`, `measure`, `height?`, plus by archetype:
  `bar` (1 dim, 1 measure; ranked), `line` / `area` (date dim, 1 measure), `multiLine` (`series`: a 2nd dim,
  or `secondMeasure`), `stackedBar` (`series`), `heatmap` (`dimension` = rows, `series` = columns),
  `dualAxis` (`secondMeasure` as a line), `donut` (≤5 categories), `scatter` (`secondMeasure`, `sizeMeasure?`),
  `diverging` (signed values), `waterfall`. Props `target` / `targetLabel` draw a reference line.
- `DumbbellChart` `queryId`, `dimension`, `from`, `to` (two measures per category: before and after).

**Your own visuals.** Every app is designed fresh for its customer; there are no AIO templates. When the story is
better told by something the kit's charts don't draw (a map or floor plan of the customer's place, a diagram, a
journey), write it as a component in the page file. It must look like this customer's world, not a generic one: a
university campus looks like a campus, a store network like a store map.
- Data: `const q = useQuery('<queryId>')`; the rows are `(q.result as {rows?: Record<string, unknown>[]})?.rows ?? []`,
  keyed by the query's field aliases; read numbers with `numericCellValue(row[alias])`. Wrap the visual in
  `<ChartCard title="…"><QueryBoundary queryId="…" skeleton={<Skeleton variant="chart" height={420} />}>{() => <YourVisual />}</QueryBoundary></ChartCard>`.
  QueryBoundary's children must be a function (it calls them once the data is ready); `<YourVisual />` on its own
  crashes the page in the org with "f is not a function".
- Draw with inline SVG (or divs), sized from `const { ref, width } = useContainerWidth<HTMLDivElement>()` (put `ref` on the container), never a
  fixed viewBox that scales its text. Colors from the theme (`var(--sem-danger)`, `var(--sem-success)`,
  `color-mix(in srgb, var(--sem-danger) 40%, transparent)`, the accent), so light and dark both read.
- Positions: measures named `<Thing> X` / `<Thing> Y` are 0-100 grid positions; query them with `avg`.
- Hover tooltips: read the event in the handler before any state update (`const r = e.currentTarget.getBoundingClientRect();
  setTip({…r…})`). React clears `e.currentTarget` once the handler returns, so reading it inside `setTip(t => …)` crashes.
- Every query it uses is in the spec and is checked like the others. Keep it to one or two custom visuals; the
  kit's charts do the rest.
