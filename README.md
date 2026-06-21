# Group05 DIC2026 Assignment 3

Event-driven serverless customer-review processing using MiniStack-compatible
S3, Lambda, DynamoDB, DynamoDB streams, and SSM Parameter Store.

## Architecture Overview

1. A single review JSON file is uploaded to the S3 input bucket.
2. S3 `ObjectCreated` triggers the `preprocess` Lambda.
3. `preprocess` reads `summary`, `reviewText`, and `overall`, normalizes text,
   and writes a review item to DynamoDB.
4. DynamoDB stream `INSERT` events trigger `profanity-check` and
   `sentiment-analysis`.
5. `profanity-check` updates review profanity fields and increments customer
   impolite counts. Users are banned after more than three impolite reviews.
6. `sentiment-analysis` writes positive, neutral, or negative sentiment.
7. The review status becomes `COMPLETE` only after both downstream checks finish.

All bucket and table names are retrieved from SSM Parameter Store.

## Setup

```bash
export MINISTACK_ENDPOINT=http://localhost:4566
export AWS_ACCESS_KEY_ID=test
export AWS_SECRET_ACCESS_KEY=test
export AWS_DEFAULT_REGION=us-east-1
python -m pip install boto3 pytest
cd src
bash run.sh
```

`src/run.sh` creates the bucket, tables, SSM parameters, Lambda functions, and
event triggers. It also updates Lambda code/configuration when rerun.

## Execution

Upload one review:

```bash
cd src
aws --endpoint-url=$MINISTACK_ENDPOINT s3 cp test_clean.json s3://dic-reviews-input/test_clean.json
```

Run event-driven batch processing:

```bash
cd src
python upload_and_wait.py --mode event --workers 16
```

Collect statistics from already processed DynamoDB data:

```bash
python upload_and_wait.py --mode stats-only
```

Optional fast local statistics for large datasets:

```bash
python upload_and_wait.py --mode fast-local-stats
```

The fast local mode is a documented performance aid. It does not replace the
event-driven pipeline used for demonstrations and integration tests.

## Tests

After MiniStack is running and resources are deployed:

```bash
cd src
python -m pytest tests
```

The tests verify preprocessing output, profanity detection, sentiment
classification, impolite review counting, and banning after more than three
impolite reviews.

## Output Files

- `src/results.txt`: generated statistics from `upload_and_wait.py`
- `docs/instructions.md`: operational instructions for deployment, tests, and cleanup
- `docs/report_draft.md`: report draft with architecture diagram and result placeholders

## Known Limitations

- MiniStack event delivery can be slow for the complete 80k review dataset.
  `upload_and_wait.py` now uses concurrent S3 uploads and paginated scans, but
  full event-driven processing may still be limited by cluster performance.
- Final statistics should not be invented. Generate them on the target cluster
  and copy the values from `src/results.txt` into the final report.
- `report.pdf` and `instructions.pdf` still need to be rendered from the
  Markdown sources before final submission if the professor requires PDFs.

## Assignment Compliance Checklist

- [x] Processes customer reviews
- [x] Starts from a single-review S3 upload
- [x] Uses at least three Lambdas: preprocessing, profanity check, sentiment analysis
- [x] Uses S3 and DynamoDB stream events for invocation chaining
- [x] Considers `summary`, `reviewText`, and `overall`
- [x] Reads bucket/table names from SSM Parameter Store
- [x] Integration tests cover preprocessing
- [x] Integration tests cover profanity check
- [x] Integration tests cover sentiment analysis
- [x] Integration tests cover impolite review counting
- [x] Integration tests cover banning after more than three impolite reviews
- [x] Statistics script reports sentiment counts, profanity failures, and banned users
- [ ] Render final `report.pdf`
- [ ] Render final `instructions.pdf`
