"""What to load. To follow another service, add its AWS service code here."""

AWS = "https://pricing.us-east-1.amazonaws.com"

REGION = "us-east-1"
REGION_NAME = "US East (N. Virginia)"

# AWS puts this prefix on some usage types in this region and not on others,
# and sometimes adds or drops it later. It never changes what is being sold.
USAGE_PREFIX = "USE1-"

# AWS service code -> the name people use.
SERVICES = {
    "AWSGlue": "Glue",
    "AmazonAthena": "Athena",
    "AmazonMWAA": "MWAA (Airflow)",
    "AmazonStates": "Step Functions",
    "AmazonRedshift": "Redshift",
    "AmazonS3": "S3",
    "AmazonCloudWatch": "CloudWatch",
}
