resource "random_password" "db" {
  length  = 32
  special = false
}

resource "random_password" "jwt" {
  length  = 64
  special = false
}

resource "aws_secretsmanager_secret" "app" {
  name_prefix = "${local.name}-"
}

resource "aws_secretsmanager_secret_version" "app" {
  secret_id     = aws_secretsmanager_secret.app.id
  secret_string = jsonencode({ db_password = random_password.db.result, jwt_secret = random_password.jwt.result })
}

resource "aws_db_subnet_group" "main" {
  name       = local.name
  subnet_ids = aws_subnet.private[*].id
}

resource "aws_db_instance" "main" {
  identifier                = local.name
  engine                    = "postgres"
  engine_version            = "16"
  instance_class            = "db.t4g.micro"
  allocated_storage         = 20
  storage_type              = "gp3"
  storage_encrypted         = true
  db_name                   = "telerehab"
  username                  = "telerehab"
  password                  = random_password.db.result
  db_subnet_group_name      = aws_db_subnet_group.main.name
  vpc_security_group_ids    = [aws_security_group.database.id]
  multi_az                  = var.high_availability # a second, always up-to-date copy in the other data centre
  backup_retention_period   = var.backup_days
  deletion_protection       = var.high_availability
  skip_final_snapshot       = !var.high_availability
  final_snapshot_identifier = "${local.name}-final"
  apply_immediately         = true
}
