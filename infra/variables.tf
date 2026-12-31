variable "region" {
  description = "Mumbai is the closest AWS region to Sri Lanka."
  default     = "ap-south-1"
}

variable "high_availability" {
  description = "false: one copy of everything, cheaper, for development. true: two copies in two data centres."
  type        = bool
  default     = false
}

variable "alert_email" {
  description = "Receives alarms and budget warnings."
}

variable "monthly_budget_usd" {
  default = "100"
}

variable "github_repository" {
  description = "owner/name of your repository, for example shane/telerehab"
}

variable "backup_days" {
  description = "Days of automatic database backups. Some new free AWS accounts allow only 1."
  default     = 7
}

locals {
  name     = "telerehab"
  zones    = ["${var.region}a", "${var.region}b"]
  services = { auth = "/api/auth/*", clinical = "/api/clinical/*", sync = "/fog/*" }
  copies   = var.high_availability ? 2 : 1
}
