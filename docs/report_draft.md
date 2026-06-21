# Data-intensive Computing Assignment 3 Report Draft

## Introduction

This project implements an event-driven serverless application for processing
customer reviews using MiniStack-compatible PaaS services. The application
starts when a single review JSON object is uploaded to S3 and then runs a chain
of Lambda functions to preprocess text, check profanity, classify sentiment,
and update DynamoDB tables.

## Problem Overview

The assignment requires processing customer reviews with the fields `summary`,
`reviewText`, and `overall`. For each review, the system must report:

- number of positive reviews
- number of neutral reviews
- number of negative reviews
- number of reviews that failed profanity check
- banned users, if any

Users are banned after more than three impolite reviews.

## Methodology and Approach

Each review is uploaded as one object in the S3 input bucket. The preprocessing
Lambda reads the object, normalizes `summary` and `reviewText`, preserves the
`overall` rating, and writes one item to the reviews DynamoDB table. DynamoDB
streams then trigger the profanity and sentiment Lambdas.

Resource names are read from SSM Parameter Store:

- `/dic/reviews/bucket`
- `/dic/reviews/table`
- `/dic/customers/table`

The profanity Lambda checks normalized text, updates the review result, and
atomically increments the customer's impolite-review count. If the count is
greater than three, the customer is marked as banned. The sentiment Lambda uses
review text, summary text, and the numeric overall rating to classify reviews as
positive, neutral, or negative.

`COMPLETE` status is written only after both profanity and sentiment processing
have finished.

## Architecture Diagram

```mermaid
flowchart LR
    A["S3 input bucket<br/>single review JSON uploaded"] -->|ObjectCreated| B["preprocess Lambda"]
    B --> C["DynamoDB reviews table<br/>normalized review item"]
    C -->|DynamoDB stream INSERT| D["profanity-check Lambda"]
    C -->|DynamoDB stream INSERT| E["sentiment-analysis Lambda"]
    D --> C
    E --> C
    D --> F["DynamoDB customers table<br/>impolite_count, banned"]
    G["SSM Parameter Store"] --> B
    G --> D
    G --> E
```

## Trigger Events and PaaS Services

- S3 `ObjectCreated`: starts preprocessing for each uploaded review.
- DynamoDB stream `INSERT`: starts profanity checking.
- DynamoDB stream `INSERT`: starts sentiment analysis.
- SSM Parameter Store: stores resource names used by Lambda functions.
- DynamoDB reviews table: stores normalized review state and result fields.
- DynamoDB customers table: stores impolite counts and banned-user state.

## Results

Final full-dataset numbers should be generated on the LBD cluster after
MiniStack deployment:

```bash
cd src
python upload_and_wait.py --mode event --workers 16
```

If the full event-driven run is too slow, run the documented local statistics
mode and label the results as locally computed:

```bash
python upload_and_wait.py --mode fast-local-stats
```

Placeholder table:

| Metric | Value | Source |
| --- | ---: | --- |
| Positive reviews | TODO | `src/results.txt` |
| Neutral reviews | TODO | `src/results.txt` |
| Negative reviews | TODO | `src/results.txt` |
| Failed profanity check | TODO | `src/results.txt` |
| Banned users | TODO | `src/results.txt` |

## Conclusions

The project satisfies the required event-driven serverless architecture by using
S3, Lambda, DynamoDB, DynamoDB streams, and SSM Parameter Store. The integration
tests verify the main behavioral requirements, while the batch/statistics script
supports both authoritative event-driven processing and a clearly documented
fast local statistics mode for large datasets.
