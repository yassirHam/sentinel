###############################################################################
# Sentinel FinOps Budgets & Cost Anomaly Module (Jalal Grini — Terraform rotation)
#
# Provisions:
#   * KMS-encrypted SNS topic for FinOps budget & anomaly alerts
#   * Least-privilege SNS topic policy for AWS Budgets & Cost Anomaly Detection
#   * Monthly AWS Budgets guardrail (80% forecasted warning, 100% actual critical)
#   * AWS Cost Explorer Dimensional Anomaly Monitor + daily SNS subscription
###############################################################################

resource "aws_sns_topic" "budget_alerts" {
  name              = "${var.name}-finops-alerts"
  kms_master_key_id = var.kms_key_arn
  tags              = var.tags
}

data "aws_iam_policy_document" "sns_publish" {
  statement {
    sid     = "AllowBudgetsAndCostAnomalyPublish"
    effect  = "Allow"
    actions = ["SNS:Publish"]
    principals {
      type        = "Service"
      identifiers = ["budgets.amazonaws.com", "costalerts.amazonaws.com"]
    }
    resources = [aws_sns_topic.budget_alerts.arn]
  }
}

resource "aws_sns_topic_policy" "budget_alerts" {
  arn    = aws_sns_topic.budget_alerts.arn
  policy = data.aws_iam_policy_document.sns_publish.json
}

resource "aws_budgets_budget" "monthly" {
  name         = "${var.name}-monthly-budget"
  budget_type  = "COST"
  limit_amount = tostring(var.monthly_budget_limit_usd)
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  cost_filter {
    name   = "TagKeyValue"
    values = ["user:CostCenter$${var.cost_center_tag}"]
  }

  notification {
    comparison_operator       = "GREATER_THAN"
    threshold                 = var.warning_threshold_percent
    threshold_type            = "PERCENTAGE"
    notification_type         = "FORECASTED"
    subscriber_sns_topic_arns = [aws_sns_topic.budget_alerts.arn]
  }

  notification {
    comparison_operator       = "GREATER_THAN"
    threshold                 = var.critical_threshold_percent
    threshold_type            = "PERCENTAGE"
    notification_type         = "ACTUAL"
    subscriber_sns_topic_arns = [aws_sns_topic.budget_alerts.arn]
  }

  tags = var.tags
}

resource "aws_ce_anomaly_monitor" "service" {
  name              = "${var.name}-service-anomaly-monitor"
  monitor_type      = "DIMENSIONAL"
  monitor_dimension = "SERVICE"
  tags              = var.tags
}

resource "aws_ce_anomaly_subscription" "alerts" {
  name      = "${var.name}-anomaly-subscription"
  frequency = "IMMEDIATE"

  monitor_arn_list = [aws_ce_anomaly_monitor.service.arn]

  subscriber {
    type    = "SNS"
    address = aws_sns_topic.budget_alerts.arn
  }

  threshold_expression {
    dimension {
      key           = "ANOMALY_TOTAL_IMPACT_ABSOLUTE"
      match_options = ["GREATER_THAN_OR_EQUAL"]
      values        = [tostring(var.anomaly_threshold_usd)]
    }
  }

  tags = var.tags
}
