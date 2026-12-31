output "address" {
  description = "Open this in a browser. It is also CLOUD_URL of every fog node."
  value       = "https://${aws_cloudfront_distribution.main.domain_name}"
}

output "github_role_arn" {
  description = "Save this as the GitHub variable AWS_ROLE_ARN."
  value       = aws_iam_role.github.arn
}
