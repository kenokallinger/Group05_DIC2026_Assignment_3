import json
import os
import boto3
from profanityfilter import ProfanityFilter

endpoint = os.environ.get("MINISTACK_ENDPOINT")
if not endpoint and os.environ.get("STAGE") == "local":
    endpoint = "http://localhost:4566"

dynamodb = boto3.resource("dynamodb", endpoint_url=endpoint)
ssm = boto3.client("ssm", endpoint_url=endpoint)

pf = ProfanityFilter()

def get_param(name):
    """Read DynamoDB table names from SSM Parameter Store."""
    return ssm.get_parameter(Name=name)["Parameter"]["Value"]

def get_bad_words(text):
    """
    Detect which words in `text` are treated as profanity by ProfanityFilter.
    Returns a list of bad words.
    """
    censored = pf.censor(text)
    orig_words = text.split()
    censored_words = censored.split()
    bad = []
    for ow, cw in zip(orig_words, censored_words):
        # A censored word becomes exactly '****' (or a string of asterisks)
        if cw != ow and set(cw) == {'*'}:
            bad.append(ow)
    return bad

def handler(event, context):
    """Check processed review text for profanity and update review/customer state.

    Trigger: DynamoDB stream INSERT from the reviews table.
    Reads: normalized tokens produced from `summary` and `reviewText`.
    Writes: profanity result to the reviews table and an atomic impolite-review
    counter to the customers table. A reviewer is banned after more than three
    impolite reviews.
    """
    reviews_table_name = get_param("/dic/reviews/table")
    customers_table_name = get_param("/dic/customers/table")
    reviews_table = dynamodb.Table(reviews_table_name)
    customers_table = dynamodb.Table(customers_table_name)

    for record in event.get("Records", []):
        if record.get("eventName") != "INSERT":
            continue
        new_image = record["dynamodb"]["NewImage"]
        # Convert DynamoDB JSON to plain dict
        item = {k: list(v.values())[0] for k, v in new_image.items()}
        review_id = item["reviewId"]
        reviewer_id = item["reviewerID"]
        tokens = json.loads(item.get("preprocessedTokens", "[]"))

        text = " ".join(tokens)
        is_clean = pf.is_clean(text)
        bad_words = get_bad_words(text) if not is_clean else []

        # Update Reviews table
        reviews_table.update_item(
            Key={"reviewId": review_id},
            UpdateExpression="SET profanity_pass = :p, bad_words_found = :b, #st = :s",
            ExpressionAttributeNames={"#st": "status"},
            ExpressionAttributeValues={
                ":p": is_clean,
                ":b": json.dumps(bad_words),
                ":s": "PROFANITY_CHECKED"
            }
        )
        current_review = reviews_table.get_item(Key={"reviewId": review_id}).get("Item", {})
        if "sentiment_label" in current_review:
            reviews_table.update_item(
                Key={"reviewId": review_id},
                UpdateExpression="SET #st = :s",
                ExpressionAttributeNames={"#st": "status"},
                ExpressionAttributeValues={":s": "COMPLETE"}
            )

        if not is_clean:
            # atomic increment using ADD
            customers_table.update_item(
                Key={"reviewerID": reviewer_id},
                UpdateExpression="ADD impolite_count :inc",
                ExpressionAttributeValues={":inc": 1}
            )
            # check if count > 3 and set banned
            resp = customers_table.get_item(Key={"reviewerID": reviewer_id})
            count = resp.get("Item", {}).get("impolite_count", 0)
            if count > 3:
                customers_table.update_item(
                    Key={"reviewerID": reviewer_id},
                    UpdateExpression="SET banned = :b",
                    ExpressionAttributeValues={":b": True}
                )

    return {"statusCode": 200}
