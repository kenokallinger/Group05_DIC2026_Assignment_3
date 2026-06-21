"""Upload reviews to MiniStack and collect assignment statistics.

Default mode keeps the real event-driven architecture intact: each review is
uploaded as one S3 object, S3 triggers preprocessing, and DynamoDB streams
trigger profanity and sentiment Lambdas. This is the mode to use for demos and
integration tests.

For large datasets, MiniStack Lambda event delivery can be much slower than the
assignment data size. `--mode fast-local-stats` computes the same required
summary fields directly from the JSON-lines dataset without invoking AWS
services. Use that mode only for quick exploratory statistics and clearly label
the output as locally computed in the report.
"""

import argparse
import json
import os
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import boto3

AWS_ENDPOINT = os.environ.get("MINISTACK_ENDPOINT", "http://localhost:4566")
DEFAULT_DATASET = Path(__file__).resolve().parents[1] / "data" / "reviews_devset.json"
DEFAULT_RESULTS = Path(__file__).resolve().parent / "results.txt"
BAD_WORDS = {"damn", "shit", "fuck", "fucking", "bitch", "bastard", "asshole"}


def aws_clients():
    """Create MiniStack-compatible boto3 clients/resources."""
    s3 = boto3.client("s3", endpoint_url=AWS_ENDPOINT)
    dynamodb = boto3.resource("dynamodb", endpoint_url=AWS_ENDPOINT)
    ssm = boto3.client("ssm", endpoint_url=AWS_ENDPOINT)
    bucket = ssm.get_parameter(Name="/dic/reviews/bucket")["Parameter"]["Value"]
    reviews_table = dynamodb.Table(ssm.get_parameter(Name="/dic/reviews/table")["Parameter"]["Value"])
    customers_table = dynamodb.Table(ssm.get_parameter(Name="/dic/customers/table")["Parameter"]["Value"])
    return s3, bucket, reviews_table, customers_table


def paginated_scan(table, **kwargs):
    """Yield all DynamoDB scan items, following LastEvaluatedKey."""
    scan_kwargs = dict(kwargs)
    while True:
        response = table.scan(**scan_kwargs)
        yield from response.get("Items", [])
        last_key = response.get("LastEvaluatedKey")
        if not last_key:
            break
        scan_kwargs["ExclusiveStartKey"] = last_key


def iter_reviews(dataset_path, limit=None):
    """Stream JSON-lines reviews from disk without loading the whole dataset."""
    with open(dataset_path, "r", encoding="utf-8") as handle:
        for index, line in enumerate(handle):
            if limit is not None and index >= limit:
                break
            line = line.strip()
            if line:
                yield index, json.loads(line)


def upload_one(s3, bucket, index, review):
    """Upload a single review object so S3 can trigger the Lambda chain."""
    key = f"review_{index:06d}.json"
    s3.put_object(Bucket=bucket, Key=key, Body=json.dumps(review).encode("utf-8"))
    return key


def upload_reviews(dataset_path, limit, workers):
    """Upload reviews concurrently while preserving one-object-per-review input."""
    s3, bucket, reviews_table, customers_table = aws_clients()
    futures = []
    uploaded = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for index, review in iter_reviews(dataset_path, limit):
            futures.append(pool.submit(upload_one, s3, bucket, index, review))
        for future in as_completed(futures):
            future.result()
            uploaded += 1
            if uploaded % 1000 == 0:
                print(f"Uploaded {uploaded} reviews...")
    return uploaded, reviews_table, customers_table


def count_completed(reviews_table):
    """Count reviews whose status confirms both profanity and sentiment finished."""
    return sum(
        1
        for _ in paginated_scan(
            reviews_table,
            FilterExpression="#st = :s",
            ExpressionAttributeNames={"#st": "status"},
            ExpressionAttributeValues={":s": "COMPLETE"},
            ProjectionExpression="reviewId,#st",
        )
    )


def wait_for_processing(reviews_table, expected, poll_interval, timeout):
    """Poll DynamoDB until all expected reviews reach COMPLETE or timeout."""
    deadline = time.time() + timeout if timeout else None
    while True:
        completed = count_completed(reviews_table)
        print(f"{completed}/{expected} completed")
        if completed >= expected:
            return completed
        if deadline and time.time() >= deadline:
            raise TimeoutError(f"Timed out with {completed}/{expected} completed")
        time.sleep(poll_interval)


def collect_dynamodb_statistics(reviews_table, customers_table):
    """Collect required result statistics from DynamoDB using paginated scans."""
    counts = Counter()
    for item in paginated_scan(reviews_table):
        label = item.get("sentiment_label")
        if label in {"positive", "neutral", "negative"}:
            counts[label] += 1
        if item.get("profanity_pass") is False:
            counts["profanity_fail"] += 1

    banned_users = [
        item["reviewerID"]
        for item in paginated_scan(
            customers_table,
            FilterExpression="banned = :b",
            ExpressionAttributeValues={":b": True},
        )
    ]
    return counts, banned_users


def local_sentiment(review):
    """Fast local sentiment rule that considers text plus the overall rating."""
    text = f"{review.get('reviewText', '')} {review.get('summary', '')}".lower()
    overall = float(review.get("overall", 0) or 0)
    positive_words = {"good", "great", "excellent", "fantastic", "love", "perfect", "wonderful"}
    negative_words = {"bad", "awful", "horrible", "terrible", "waste", "poor", "broken"}
    score = sum(word in text for word in positive_words) - sum(word in text for word in negative_words)
    if score > 0 or overall >= 4:
        return "positive"
    if score < 0 or (overall and overall <= 2):
        return "negative"
    return "neutral"


def has_profanity(review):
    """Fast local profanity rule over summary and reviewText."""
    text = f"{review.get('reviewText', '')} {review.get('summary', '')}".lower()
    words = {word.strip(".,!?;:'\"()[]{}") for word in text.split()}
    return bool(words & BAD_WORDS)


def collect_fast_local_statistics(dataset_path, limit):
    """Compute approximate required statistics without invoking MiniStack."""
    counts = Counter()
    impolite_by_user = defaultdict(int)
    for _, review in iter_reviews(dataset_path, limit):
        counts[local_sentiment(review)] += 1
        if has_profanity(review):
            counts["profanity_fail"] += 1
            impolite_by_user[review.get("reviewerID", "unknown")] += 1
    banned_users = [user for user, count in impolite_by_user.items() if count > 3]
    return counts, banned_users


def write_results(path, counts, banned_users, source_label):
    """Write report-ready statistics to a text file."""
    lines = [
        f"Source: {source_label}",
        f"Positive reviews: {counts.get('positive', 0)}",
        f"Neutral reviews: {counts.get('neutral', 0)}",
        f"Negative reviews: {counts.get('negative', 0)}",
        f"Reviews failing profanity: {counts.get('profanity_fail', 0)}",
        f"Banned users: {', '.join(banned_users) if banned_users else 'None'}",
    ]
    print("\n".join(lines))
    with open(path, "w", encoding="utf-8") as out:
        out.write("\n".join(lines) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", default=str(DEFAULT_DATASET))
    parser.add_argument("--limit", type=int, default=None, help="Process only the first N reviews")
    parser.add_argument("--workers", type=int, default=16, help="Concurrent S3 uploads for event mode")
    parser.add_argument("--poll-interval", type=int, default=5)
    parser.add_argument("--timeout", type=int, default=0, help="Seconds to wait; 0 means wait forever")
    parser.add_argument("--results", default=str(DEFAULT_RESULTS))
    parser.add_argument(
        "--mode",
        choices=["event", "stats-only", "fast-local-stats"],
        default="event",
        help="event uploads to S3; stats-only reads DynamoDB; fast-local-stats reads the dataset directly",
    )
    args = parser.parse_args()

    dataset_path = Path(args.dataset)
    if args.mode == "fast-local-stats":
        counts, banned_users = collect_fast_local_statistics(dataset_path, args.limit)
        write_results(args.results, counts, banned_users, "fast local dataset scan")
        return

    if args.mode == "event":
        expected, reviews_table, customers_table = upload_reviews(dataset_path, args.limit, args.workers)
        print(f"Uploaded {expected} reviews. Waiting for processing...")
        wait_for_processing(reviews_table, expected, args.poll_interval, args.timeout)
    else:
        _, _, reviews_table, customers_table = aws_clients()

    counts, banned_users = collect_dynamodb_statistics(reviews_table, customers_table)
    write_results(args.results, counts, banned_users, "MiniStack DynamoDB")


if __name__ == "__main__":
    main()
