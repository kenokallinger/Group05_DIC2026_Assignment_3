# Assignment 3 Instructions

These instructions assume an LBD cluster or local environment with MiniStack or
LocalStack-compatible services listening on `http://localhost:4566`.

## 1. Start MiniStack

Start MiniStack with S3, Lambda, DynamoDB, and SSM enabled. If the cluster
provides a wrapper command, use the course-provided command. For a LocalStack
style setup:

```bash
export MINISTACK_ENDPOINT=http://localhost:4566
export AWS_ACCESS_KEY_ID=test
export AWS_SECRET_ACCESS_KEY=test
export AWS_DEFAULT_REGION=us-east-1
```

Confirm the endpoint is reachable:

```bash
aws --endpoint-url=$MINISTACK_ENDPOINT s3 ls
```

## 2. Install Dependencies

From the repository root:

```bash
python -m pip install boto3 pytest
```

The deployment script installs Lambda-specific dependencies from each
`requirements.txt` file while building the Lambda zip packages.

## 3. Deploy Resources

MiniStack is ephemeral, so run deployment after every fresh MiniStack start:

```bash
cd src
bash run.sh
```

The script creates:

- S3 bucket: stored in SSM as `/dic/reviews/bucket`
- Reviews table: stored in SSM as `/dic/reviews/table`
- Customers table: stored in SSM as `/dic/customers/table`
- Lambdas: `preprocess`, `profanity-check`, `sentiment-analysis`
- S3 and DynamoDB stream triggers

## 4. Upload One Test Review

```bash
cd src
aws --endpoint-url=$MINISTACK_ENDPOINT s3 cp test_clean.json s3://dic-reviews-input/test_clean.json
```

Then inspect the reviews table:

```bash
aws --endpoint-url=$MINISTACK_ENDPOINT dynamodb scan --table-name dic-reviews
```

## 5. Run Event-Driven Batch Processing

This preserves the required architecture by uploading each review as a separate
S3 object:

```bash
cd src
python upload_and_wait.py --mode event --workers 16 --timeout 0
```

For a smaller cluster test:

```bash
python upload_and_wait.py --mode event --limit 100 --workers 8 --timeout 600
```

The script writes `src/results.txt` with the required statistics after all
uploaded reviews reach `COMPLETE`.

## 6. Collect Statistics From Existing DynamoDB Results

If reviews were already uploaded and processed:

```bash
cd src
python upload_and_wait.py --mode stats-only
```

All DynamoDB scans in this script are paginated.

## 7. Optional Fast Local Statistics

MiniStack Lambda processing can be slow for the full 80k review dataset. This
mode scans the JSON-lines dataset directly and uses the same high-level
assignment fields (`summary`, `reviewText`, `overall`, reviewer ID) to produce
quick local statistics:

```bash
cd src
python upload_and_wait.py --mode fast-local-stats
```

Use this only as a clearly labelled local batch/statistics aid. The event-driven
pipeline remains the authoritative implementation for demonstrations and tests.

## 8. Run Integration Tests

After MiniStack is running and `src/run.sh` has completed:

```bash
cd src
python -m pytest tests
```

The tests verify preprocessing output, profanity detection, sentiment
classification, impolite review counting, and banning after more than three
impolite reviews.

## 9. Clean and Recreate Resources

Because MiniStack is ephemeral, the simplest reset is to restart MiniStack and
rerun:

```bash
cd src
bash run.sh
```

If a manual cleanup is needed:

```bash
aws --endpoint-url=$MINISTACK_ENDPOINT s3 rb s3://dic-reviews-input --force
aws --endpoint-url=$MINISTACK_ENDPOINT dynamodb delete-table --table-name dic-reviews
aws --endpoint-url=$MINISTACK_ENDPOINT dynamodb delete-table --table-name dic-customers
```

Then run `bash run.sh` again.
