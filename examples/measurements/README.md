# Synthetic measurements

The sample reads three invented measurements from CSV. It starts with a reader and a small test, with two deliberately open stages.

From the repository root:

```powershell
python .\examples\measurements\measurements.py
python -m unittest discover -s examples/measurements -v
python .\examples\measurements\make_plan.py .\measurements-plan.zip
```

The first command prints `3 measurements; sum=21`. The second checks the reader. The third creates an importable stage ZIP with a root `PLAN.md` and project background. It does not start AIDW or call a model.

Copy this example directory to a separate project before asking an Agent to make changes. Use **Planning and development** (Plan tab), then **Import stage package** to import the ZIP for stage one. Continue in the same example copy and import `PLAN_STAGE_2.md` only after verifying the `summary.json` result. These files describe intended outcomes, leaving concrete implementation and verification to the Planner and workers.
