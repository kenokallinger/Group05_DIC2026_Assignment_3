set -euo pipefail

# Disable Git-Bash path mangling 
export MSYS_NO_PATHCONV=1
export MSYS2_ARG_CONV_EXCL='*'

# Locate the AWS CLI executable – use Windows absolute path to avoid mangling
if command -v where &>/dev/null; then
    AWS_EXE=$(where aws 2>/dev/null | head -1)
else
    AWS_EXE="aws"
fi
# Fallback if still empty (e.g., aws not found)
if [ -z "$AWS_EXE" ]; then
    AWS_EXE="aws"
fi

export AWS_ACCESS_KEY_ID=test
export AWS_SECRET_ACCESS_KEY=test
export AWS_DEFAULT_REGION=us-east-1
export MINISTACK_ENDPOINT=http://localhost:4566


AWS="$AWS_EXE --endpoint-url=${MINISTACK_ENDPOINT}"

echo "==> Creating S3 bucket and DynamoDB tables"
${AWS} s3 mb s3://dic-reviews-input || true

${AWS} dynamodb create-table \
  --table-name dic-reviews \
  --attribute-definitions AttributeName=reviewId,AttributeType=S \
  --key-schema AttributeName=reviewId,KeyType=HASH \
  --billing-mode PAY_PER_REQUEST \
  --stream-specification StreamEnabled=true,StreamViewType=NEW_IMAGE \
  || true

${AWS} dynamodb create-table \
  --table-name dic-customers \
  --attribute-definitions AttributeName=reviewerID,AttributeType=S \
  --key-schema AttributeName=reviewerID,KeyType=HASH \
  --billing-mode PAY_PER_REQUEST \
  || true

echo "==> Storing parameters in SSM"
${AWS} ssm put-parameter --name /dic/reviews/bucket   --type String --value dic-reviews-input --overwrite
${AWS} ssm put-parameter --name /dic/reviews/table    --type String --value dic-reviews       --overwrite
${AWS} ssm put-parameter --name /dic/customers/table  --type String --value dic-customers     --overwrite

echo "==> Deploying preprocess Lambda"
(
  cd lambdas/preprocess
  rm -f lambda.zip
  zip -r lambda.zip handler.py nltk_data > /dev/null
)
${AWS} lambda create-function \
  --function-name preprocess \
  --runtime python3.11 \
  --timeout 30 \
  --zip-file fileb://lambdas/preprocess/lambda.zip \
  --handler handler.handler \
  --role arn:aws:iam::000000000000:role/lambda-role \
  --environment Variables="{NLTK_DATA=./nltk_data,STAGE=local,MINISTACK_ENDPOINT=${MINISTACK_ENDPOINT}}" \
  || true
${AWS} lambda update-function-code \
  --function-name preprocess \
  --zip-file fileb://lambdas/preprocess/lambda.zip \
  >/dev/null
${AWS} lambda update-function-configuration \
  --function-name preprocess \
  --timeout 30 \
  --environment Variables="{NLTK_DATA=./nltk_data,STAGE=local,MINISTACK_ENDPOINT=${MINISTACK_ENDPOINT}}" \
  >/dev/null

echo "==> Deploying profanity-check Lambda"
(
  cd lambdas/profanity-check
  rm -rf package lambda.zip
  mkdir package
  pip install -r requirements.txt -t package --platform manylinux2014_x86_64 --only-binary=:all:
  cp handler.py package/
  cd package && zip -r ../lambda.zip . > /dev/null
)
${AWS} lambda create-function \
  --function-name profanity-check \
  --runtime python3.11 \
  --timeout 10 \
  --zip-file fileb://lambdas/profanity-check/lambda.zip \
  --handler handler.handler \
  --role arn:aws:iam::000000000000:role/lambda-role \
  || true
${AWS} lambda update-function-code \
  --function-name profanity-check \
  --zip-file fileb://lambdas/profanity-check/lambda.zip \
  >/dev/null
${AWS} lambda update-function-configuration \
  --function-name profanity-check \
  --timeout 10 \
  --environment Variables="{STAGE=local,MINISTACK_ENDPOINT=${MINISTACK_ENDPOINT}}" \
  >/dev/null

echo "==> Deploying sentiment-analysis Lambda"
(
  cd lambdas/sentiment-analysis
  rm -rf package lambda.zip
  mkdir package
  pip install -r requirements.txt -t package --platform manylinux2014_x86_64 --only-binary=:all:
  rm -rf package/regex package/regex*.dist-info
  cp handler.py package/

  cp -r ../preprocess/nltk_data package/
  cd package && zip -r ../lambda.zip . > /dev/null
)
${AWS} lambda create-function \
  --function-name sentiment-analysis \
  --runtime python3.11 \
  --timeout 10 \
  --zip-file fileb://lambdas/sentiment-analysis/lambda.zip \
  --handler handler.handler \
  --role arn:aws:iam::000000000000:role/lambda-role \
  --environment Variables="{NLTK_DATA=./nltk_data,STAGE=local,MINISTACK_ENDPOINT=${MINISTACK_ENDPOINT}}" \
  || true
${AWS} lambda update-function-code \
  --function-name sentiment-analysis \
  --zip-file fileb://lambdas/sentiment-analysis/lambda.zip \
  >/dev/null
${AWS} lambda update-function-configuration \
  --function-name sentiment-analysis \
  --timeout 10 \
  --environment Variables="{NLTK_DATA=./nltk_data,STAGE=local,MINISTACK_ENDPOINT=${MINISTACK_ENDPOINT}}" \
  >/dev/null

echo "==> Setting up S3 trigger for preprocess"
PREPROCESS_ARN=$(${AWS} lambda get-function --function-name preprocess --query Configuration.FunctionArn --output text)
${AWS} s3api put-bucket-notification-configuration \
  --bucket dic-reviews-input \
  --notification-configuration "{\"LambdaFunctionConfigurations\":[{\"LambdaFunctionArn\":\"${PREPROCESS_ARN}\",\"Events\":[\"s3:ObjectCreated:*\"]}]}" \
  || true

echo "==> Connecting DynamoDB stream to profanity-check and sentiment-analysis"
STREAM_ARN=$(${AWS} dynamodb describe-table --table-name dic-reviews --query Table.LatestStreamArn --output text)

PROFANITY_ARN=$(${AWS} lambda get-function --function-name profanity-check --query Configuration.FunctionArn --output text)
${AWS} lambda create-event-source-mapping \
  --function-name profanity-check \
  --event-source-arn ${STREAM_ARN} \
  --starting-position LATEST \
  || true

SENTIMENT_ARN=$(${AWS} lambda get-function --function-name sentiment-analysis --query Configuration.FunctionArn --output text)
${AWS} lambda create-event-source-mapping \
  --function-name sentiment-analysis \
  --event-source-arn ${STREAM_ARN} \
  --starting-position LATEST \
  || true

echo "==> Setup complete"
