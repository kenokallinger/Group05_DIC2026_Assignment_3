import json
import os
import re
import boto3
from nltk.corpus import stopwords
from nltk.stem import WordNetLemmatizer

import nltk
nltk.data.path.append(os.path.join(os.path.dirname(__file__), 'nltk_data'))

endpoint = os.environ.get("MINISTACK_ENDPOINT")
if not endpoint and os.environ.get("STAGE") == "local":
    endpoint = "http://localhost:4566"

s3 = boto3.client("s3", endpoint_url=endpoint)
dynamodb = boto3.resource("dynamodb", endpoint_url=endpoint)
ssm = boto3.client("ssm", endpoint_url=endpoint)

stop_words = set(stopwords.words("english"))
lemmatizer = WordNetLemmatizer()

def get_param(name):
    """Read bucket/table names from SSM instead of hardcoding resources."""
    return ssm.get_parameter(Name=name)["Parameter"]["Value"]

def preprocess_text(text):
    """Normalize raw review text into lowercase, lemmatized content tokens."""
    if not text:
        return []
    text = text.lower()
    tokens = re.split(
        r"[\s\t\d\(\)\[\]\{\}\.\!\?\,\;\:\+\=\-\_\"\'\`\~\#\@\&\*\%\€\$\§\\\/]+",
        text
    )
    tokens = [lemmatizer.lemmatize(t) for t in tokens
              if t and len(t) > 1 and t not in stop_words]
    return tokens

def iter_s3_records(event):
    """Parse S3 notification events robustly, skipping test events."""
    if not isinstance(event, dict):
        return []
    # MiniStack sends a test event after setting up the bucket notification
    if event.get("Event") == "s3:TestEvent":
        print("Received S3 test event – ignoring.")
        return []
    if isinstance(event.get("Records"), list):
        return event["Records"]

    if "s3" in event:
        return [event]
    return []

def handler(event, context):
    """Process S3 review uploads and write normalized review items to DynamoDB."""
    bucket = get_param("/dic/reviews/bucket")
    table_name = get_param("/dic/reviews/table")
    table = dynamodb.Table(table_name)

    for record in iter_s3_records(event):
        key = record["s3"]["object"]["key"]
        response = s3.get_object(Bucket=bucket, Key=key)
        review = json.loads(response["Body"].read().decode("utf-8"))

        review_text = review.get("reviewText", "")
        summary = review.get("summary", "")
        overall = review.get("overall", 0.0)
        reviewer_id = review.get("reviewerID", "unknown")
        asin = review.get("asin", "")
        category = review.get("category", "")

        tokens_text = preprocess_text(review_text)
        tokens_summary = preprocess_text(summary)
        all_tokens = tokens_text + tokens_summary

        item = {
            "reviewId": key,
            "reviewerID": reviewer_id,
            "asin": asin,
            "originalText": review_text,
            "originalSummary": summary,
            "overall": str(overall),
            "category": category,
            "preprocessedTokens": json.dumps(all_tokens),
            "status": "PROCESSED"
        }
        table.put_item(Item=item)

    return {"statusCode": 200}
