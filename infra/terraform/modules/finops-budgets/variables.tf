variable "name" {
  description = "Base name for FinOps budget, SNS topic, and anomaly monitor."
  type        = string

  validation {
    condition     = can(regex("^[a-z0-9-]+$", var.name))
    error_message = "name must contain only lowercase letters, digits, and hyphens."
  }
}

variable "monthly_budget_limit_usd" {
  description = "Monthly AWS spend limit in USD for this environment."
  type        = number

  validation {
    condition     = var.monthly_budget_limit_usd >= 10
    error_message = "monthly_budget_limit_usd must be at least 10 USD."
  }
}

variable "warning_threshold_percent" {
  description = "Forecasted/actual percentage threshold for warning notifications."
  type        = number
  default     = 80

  validation {
    condition     = var.warning_threshold_percent > 0 && var.warning_threshold_percent < 100
    error_message = "warning_threshold_percent must be between 1 and 99."
  }
}

variable "critical_threshold_percent" {
  description = "Actual percentage threshold for critical budget breach alerts."
  type        = number
  default     = 100

  validation {
    condition     = var.critical_threshold_percent >= 50 && var.critical_threshold_percent <= 200
    error_message = "critical_threshold_percent must be between 50 and 200."
  }
}

variable "anomaly_threshold_usd" {
  description = "Daily cost anomaly threshold in USD."
  type        = number
  default     = 25

  validation {
    condition     = var.anomaly_threshold_usd >= 5
    error_message = "anomaly_threshold_usd must be at least 5 USD."
  }
}

variable "cost_center_tag" {
  description = "CostCenter tag value used to scope the monthly budget."
  type        = string
  default     = "tdia3-sentinel"
}

variable "kms_key_arn" {
  description = "KMS key ARN used to encrypt the FinOps SNS alert topic."
  type        = string
}

variable "tags" {
  description = "Common tags applied to all FinOps resources."
  type        = map(string)
  default     = {}
}
