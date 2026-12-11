# Where alerts go. It lives in this permanent layer so the email subscription is confirmed once,
# not after every rebuild; an idle SNS topic costs nothing.
resource "aws_sns_topic" "alerts" {
  name              = "${var.project}-sns-alerts"
  kms_master_key_id = "alias/aws/sns"
}

resource "aws_sns_topic_subscription" "email" {
  count     = var.alert_email == "" ? 0 : 1
  topic_arn = aws_sns_topic.alerts.arn
  protocol  = "email"
  endpoint  = var.alert_email
}
