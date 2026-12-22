# ORION on Sentinel

Keep the two repositories side by side. From the Sentinel root run

```bash
export ORION_REVISION=$(git -C ../orion rev-parse HEAD)
docker compose run --build --rm orion
```

CI uses the commit in `integration/orion.rev`. The opt-in Compose job runs
as UID 10001 with a read-only root, temporary scratch space and a named
tracking volume. It generates synthetic widgets in isolation, trains the
CPU CNN, evaluates the held-out set and prints the MLflow run ID.
To inspect runs inside the same volume use

```bash
docker compose run --rm --entrypoint python orion -c 'import mlflow; print(mlflow.search_runs(experiment_names=["sentinel-orion-evaluation"], output_format="list"))'
```

For a local file store or an authenticated tracking server, install CPU
torch 2.8.0, torchvision 0.23.0 and `integration/requirements.txt` in a
Python 3.12 environment. Run from Sentinel with

```bash
ORION_REVISION=$(git -C ../orion rev-parse HEAD) python integration/pipeline.py
python integration/pipeline.py --run ../orion/runs/<experiment>
```

The second command evaluates an existing run without retraining. Set
`MLFLOW_TRACKING_URI` for a trusted remote store. Otherwise runs stay in
`mlruns/`. The experiment records parameters, numeric metrics, revision,
manifest, available reports, predictions and checkpoint. Failed processes
propagate their exit status to CI and mark the MLflow run failed.
Only send approved datasets and artifacts to a remote tracker.

## Verification

The CPU run on ORION 3ae7055 used seed 42. Of 60 held-out synthetic
images, 48 good items were accepted, all four scratches and seven of
eight spots were detected. Defect F1 was 0.957 (bootstrap interval
0.857–1.000), Brier score 0.194. These numbers verify the integration.
See ORION's research reports for real data and modality comparisons.
