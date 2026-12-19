"""Create the approved SNS -> Lambda -> DynamoDB audit stack in eu-west-3.

Uses the host AWS credential chain. Does not print or store credentials.
"""
import json
from pathlib import Path
import sys
import time
import uuid

import boto3
from botocore.exceptions import BotoCoreError, ClientError

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / ".eventhub-aws-audit.json"
REGION = "eu-west-3"


def ref(name):
    return {"Ref": name}


def getatt(name, attr):
    return {"Fn::GetAtt": [name, attr]}


def template():
    source = (ROOT / "functions/notification_audit/handler.py").read_text(encoding="utf-8")
    sub = lambda value: {"Fn::Sub": value}
    resources = {
        "Table": {"Type": "AWS::DynamoDB::Table", "Properties": {
            "BillingMode": "PAY_PER_REQUEST",
            "AttributeDefinitions": [{"AttributeName": "event_id", "AttributeType": "S"}],
            "KeySchema": [{"AttributeName": "event_id", "KeyType": "HASH"}],
            "TimeToLiveSpecification": {"AttributeName": "expires_at", "Enabled": True}}},
        "Topic": {"Type": "AWS::SNS::Topic"},
        "FailureQueue": {"Type": "AWS::SQS::Queue", "Properties": {
            "SqsManagedSseEnabled": True, "MessageRetentionPeriod": 1209600}},
        "QueuePolicy": {"Type": "AWS::SQS::QueuePolicy", "Properties": {
            "Queues": [ref("FailureQueue")], "PolicyDocument": {"Version": "2012-10-17", "Statement": [
                {"Sid": "AllowTopicFailures", "Effect": "Allow", "Principal": {"Service": "sns.amazonaws.com"},
                 "Action": "sqs:SendMessage", "Resource": getatt("FailureQueue", "Arn"),
                 "Condition": {"ArnEquals": {"aws:SourceArn": ref("Topic")},
                               "StringEquals": {"aws:SourceAccount": ref("AWS::AccountId")}}},
                {"Sid": "DenyInsecureTransport", "Effect": "Deny", "Principal": "*", "Action": "sqs:*",
                 "Resource": getatt("FailureQueue", "Arn"), "Condition": {"Bool": {"aws:SecureTransport": "false"}}}
            ]}}},
        "LogGroup": {"Type": "AWS::Logs::LogGroup", "Properties": {
            "LogGroupName": sub("/aws/lambda/${AWS::StackName}-notification-audit"), "RetentionInDays": 7}},
        "Role": {"Type": "AWS::IAM::Role", "Properties": {
            "AssumeRolePolicyDocument": {"Version": "2012-10-17", "Statement": [{
                "Effect": "Allow", "Principal": {"Service": "lambda.amazonaws.com"},
                "Action": "sts:AssumeRole"}]},
            "Policies": [{"PolicyName": "NotificationAudit", "PolicyDocument": {
                "Version": "2012-10-17", "Statement": [
                    {"Effect": "Allow", "Action": "dynamodb:PutItem", "Resource": getatt("Table", "Arn")},
                    {"Effect": "Allow", "Action": "sqs:SendMessage", "Resource": getatt("FailureQueue", "Arn")},
                    {"Effect": "Allow", "Action": ["logs:CreateLogStream", "logs:PutLogEvents"],
                     "Resource": sub("arn:${AWS::Partition}:logs:${AWS::Region}:${AWS::AccountId}:log-group:/aws/lambda/${AWS::StackName}-notification-audit:*")}
                ]}}]}},
        "Function": {"Type": "AWS::Lambda::Function", "DependsOn": "LogGroup", "Properties": {
            "FunctionName": sub("${AWS::StackName}-notification-audit"), "Runtime": "python3.12",
            "Handler": "index.lambda_handler", "Role": getatt("Role", "Arn"), "Timeout": 15, "MemorySize": 128,
            "Code": {"ZipFile": source},
            "Environment": {"Variables": {"AUDIT_TABLE_NAME": ref("Table"), "SNS_TOPIC_ARN": ref("Topic")}}}},
        "AsyncFailure": {"Type": "AWS::Lambda::EventInvokeConfig", "Properties": {
            "FunctionName": ref("Function"), "Qualifier": "$LATEST", "MaximumRetryAttempts": 2,
            "MaximumEventAgeInSeconds": 3600,
            "DestinationConfig": {"OnFailure": {"Destination": getatt("FailureQueue", "Arn")}}}},
        "InvokePermission": {"Type": "AWS::Lambda::Permission", "Properties": {
            "Action": "lambda:InvokeFunction", "FunctionName": ref("Function"), "Principal": "sns.amazonaws.com",
            "SourceArn": ref("Topic"), "SourceAccount": ref("AWS::AccountId")}},
        "Subscription": {"Type": "AWS::SNS::Subscription", "DependsOn": ["InvokePermission", "QueuePolicy"],
            "Properties": {"Protocol": "lambda", "TopicArn": ref("Topic"), "Endpoint": getatt("Function", "Arn"),
                           "RedrivePolicy": {"deadLetterTargetArn": getatt("FailureQueue", "Arn")}}},
    }
    return {"AWSTemplateFormatVersion": "2010-09-09", "Description": "EventHub private notification audit",
            "Resources": resources, "Outputs": {
                "TopicArn": {"Value": ref("Topic")}, "TableName": {"Value": ref("Table")},
                "FunctionName": {"Value": ref("Function")}, "QueueUrl": {"Value": ref("FailureQueue")}}}


def main():
    if STATE.exists():
        raise RuntimeError("A local audit stack record already exists; inspect it before creating another")
    cf = boto3.client("cloudformation", region_name=REGION)
    stack = "eventhub-audit-" + uuid.uuid4().hex[:10]
    body = json.dumps(template(), separators=(",", ":"))
    cf.validate_template(TemplateBody=body)
    cf.create_stack(StackName=stack, TemplateBody=body, Capabilities=["CAPABILITY_IAM"],
                    Tags=[{"Key": "Project", "Value": "EventHub"}])
    STATE.write_text(json.dumps({"stack_name": stack, "region": REGION}, indent=2), encoding="utf-8")
    print("Created CloudFormation stack:", stack, flush=True)
    while True:
        details = cf.describe_stacks(StackName=stack)["Stacks"][0]
        status = details["StackStatus"]
        if status.endswith("_IN_PROGRESS"):
            time.sleep(5)
            continue
        print("Stack status:", status, flush=True)
        if status != "CREATE_COMPLETE":
            events = cf.describe_stack_events(StackName=stack)["StackEvents"]
            for item in events:
                if item["ResourceStatus"].endswith("FAILED"):
                    print("Failed:", item["LogicalResourceId"], item.get("ResourceStatusReason", ""))
            raise RuntimeError("Stack creation did not complete; check CloudFormation events")
        return


if __name__ == "__main__":
    try:
        main()
    except (BotoCoreError, ClientError, RuntimeError, OSError) as error:
        if isinstance(error, ClientError):
            print("AWS error:", error.response.get("Error", {}).get("Code", "unknown"), file=sys.stderr)
        else:
            print(str(error), file=sys.stderr)
        sys.exit(1)
