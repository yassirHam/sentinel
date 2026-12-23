output "budget_name" {
  description = "Name of the AWS monthly FinOps budget."
  value       = aws_budgets_budget.monthly.name
}

output "sns_topic_arn" {
  description = "ARN of the KMS-encrypted SNS topic receiving FinOps alerts."
  value       = aws_sns_topic.budget_alerts.arn
}

output "anomaly_monitor_arn" {
  description = "ARN of the AWS Cost Explorer anomaly monitor."
  value       = aws_ce_anomaly_monitor.service.arn
}
