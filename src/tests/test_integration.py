"""Integration tests for the MiniStack event-driven review pipeline.

Run these after starting MiniStack and deploying `src/run.sh`. The tests upload
one review per S3 object and then assert the DynamoDB side effects produced by
preprocessing, profanity checking, sentiment analysis, impolite counting, and
user banning.
"""

import json
import os
import time
import uuid

import boto3
import pytest

os.environ["AWS_DEFAULT_REGION"] = "us-east-1"
os.environ["AWS_ACCESS_KEY_ID"] = "test"
os.environ["AWS_SECRET_ACCESS_KEY"] = "test"

ENDPOINT = os.environ.get("MINISTACK_ENDPOINT", "http://localhost:4566")


@pytest.fixture(scope="session")
def stack():
    """Connect to deployed MiniStack resources or skip if they are unavailable."""
    try:
        ssm = boto3.client("ssm", endpoint_url=ENDPOINT)
        dynamodb = boto3.resource("dynamodb", endpoint_url=ENDPOINT)
        resources = {
            "s3": boto3.client("s3", endpoint_url=ENDPOINT),
            "lambda": boto3.client("lambda", endpoint_url=ENDPOINT),
            "bucket": ssm.get_parameter(Name="/dic/reviews/bucket")["Parameter"]["Value"],
            "reviews_table": dynamodb.Table(
                ssm.get_parameter(Name="/dic/reviews/table")["Parameter"]["Value"]
            ),
            "customers_table": dynamodb.Table(
                ssm.get_parameter(Name="/dic/customers/table")["Parameter"]["Value"]
            ),
        }
        return resources
    except Exception as exc:
        pytest.skip(f"MiniStack resources are not deployed or reachable: {exc}")


@pytest.fixture(autouse=True)
def wait_for_lambdas(stack):
    """Ensure Lambda functions are active before uploading test reviews."""
    for function_name in ["preprocess", "profanity-check", "sentiment-analysis"]:
        stack["lambda"].get_waiter("function_active").wait(FunctionName=function_name)


def upload_review(stack, review_dict, key=None):
    """Upload one review JSON object to trigger the S3 preprocessing Lambda."""
    if key is None:
        key = f"test_{uuid.uuid4().hex}.json"
    stack["s3"].put_object(
        Bucket=stack["bucket"],
        Key=key,
        Body=json.dumps(review_dict).encode("utf-8"),
    )
    return key


def wait_for_review(stack, key, timeout=40):
    """Wait until both profanity and sentiment Lambdas have finished."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        response = stack["reviews_table"].get_item(Key={"reviewId": key})
        item = response.get("Item")
        if item and item.get("status") == "COMPLETE":
            return item
        time.sleep(1)
    raise TimeoutError(f"Review {key} was not fully processed")


def wait_for_customer(stack, reviewer_id, predicate, timeout=40):
    """Wait for eventually consistent customer-table updates."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        item = stack["customers_table"].get_item(Key={"reviewerID": reviewer_id}).get("Item", {})
        if predicate(item):
            return item
        time.sleep(1)
    raise TimeoutError(f"Customer {reviewer_id} did not reach expected state")


def test_preprocessing_output_considers_required_fields(stack):
    key = upload_review(
        stack,
        {
            "reviewerID": "test_preprocess_user",
            "asin": "A1",
            "overall": 5,
            "reviewText": "I love this compact camera",
            "summary": "Great camera",
        },
    )
    item = wait_for_review(stack, key)
    tokens = json.loads(item["preprocessedTokens"])
    assert "love" in tokens
    assert "great" in tokens
    assert item["originalSummary"] == "Great camera"
    assert item["originalText"] == "I love this compact camera"
    assert item["overall"] == "5"


def test_profanity_detection_and_impolite_counter(stack):
    reviewer_id = f"user_counter_{uuid.uuid4().hex}"
    key = upload_review(
        stack,
        {
            "reviewerID": reviewer_id,
            "overall": 1,
            "reviewText": "This is damn bad",
            "summary": "awful",
        },
    )
    item = wait_for_review(stack, key)
    assert item["profanity_pass"] is False
    customer = wait_for_customer(stack, reviewer_id, lambda value: value.get("impolite_count", 0) >= 1)
    assert customer["impolite_count"] >= 1


def test_sentiment_positive(stack):
    key = upload_review(
        stack,
        {
            "reviewerID": "test_positive_user",
            "overall": 5,
            "reviewText": "Absolutely fantastic product",
            "summary": "wonderful",
        },
    )
    item = wait_for_review(stack, key)
    assert item["sentiment_label"] == "positive"


def test_sentiment_negative(stack):
    key = upload_review(
        stack,
        {
            "reviewerID": "test_negative_user",
            "overall": 1,
            "reviewText": "Horrible product, waste of money",
            "summary": "terrible",
        },
    )
    item = wait_for_review(stack, key)
    assert item["sentiment_label"] == "negative"


def test_banning_after_more_than_three_impolite_reviews(stack):
    reviewer_id = f"user_ban_{uuid.uuid4().hex}"
    keys = [
        upload_review(
            stack,
            {
                "reviewerID": reviewer_id,
                "overall": 1,
                "reviewText": "damn shit",
                "summary": "terrible",
            },
        )
        for _ in range(4)
    ]
    for key in keys:
        wait_for_review(stack, key)
    customer = wait_for_customer(
        stack,
        reviewer_id,
        lambda value: value.get("impolite_count", 0) >= 4 and value.get("banned") is True,
    )
    assert customer["banned"] is True
    assert customer["impolite_count"] >= 4
