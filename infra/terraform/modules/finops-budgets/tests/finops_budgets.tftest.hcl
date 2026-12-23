mock_provider "aws" {
  mock_resource "aws_sns_topic" {
    defaults = { arn = "arn:aws:sns:eu-west-3:123456789012:sentinel-dev-finops-alerts" }
  }
  mock_resource "aws_ce_anomaly_monitor" {
    defaults = { arn = "arn:aws:ce::123456789012:anomalymonitor/abc" }
  }
  mock_data "aws_iam_policy_document" {
    defaults = { json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}" }
  }
}

variables {
  name                     = "sentinel-dev"
  monthly_budget_limit_usd = 500
  kms_key_arn              = "arn:aws:kms:eu-west-3:123456789012:key/abc"
}

run "budget_and_sns_are_encrypted_and_configured" {
  command = apply

  assert {
    condition     = aws_sns_topic.budget_alerts.kms_master_key_id == var.kms_key_arn
    error_message = "SNS topic must be KMS encrypted"
  }
  assert {
    condition     = aws_budgets_budget.monthly.limit_amount == "500"
    error_message = "budget limit must match monthly_budget_limit_usd"
  }
  assert {
    condition     = aws_ce_anomaly_monitor.service.monitor_dimension == "SERVICE"
    error_message = "anomaly monitor must track AWS services"
  }
}

run "rejects_too_small_budget" {
  command = plan
  variables {
    monthly_budget_limit_usd = 1
  }
  expect_failures = [var.monthly_budget_limit_usd]
}

run "rejects_invalid_name" {
  command = plan
  variables {
    name = "Invalid_Name!"
  }
  expect_failures = [var.name]
}
