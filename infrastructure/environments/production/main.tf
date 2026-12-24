locals {
  name = "credit-scoring-${local.env.short}"
  labels = {
    project     = "credit-scoring"
    environment = local.env.name
    managed-by  = "terraform"
  }
}

module "network" {
  source = "../../modules/network"

  name                = local.name
  environment         = local.env.name
  folder_id           = var.folder_id
  subnets             = local.env.subnets
  reserve_ingress_ip  = true
  deletion_protection = local.env.deletion_protection
  labels              = local.labels
}

module "kubernetes" {
  source = "../../modules/kubernetes"

  name                = local.name
  environment         = local.env.name
  folder_id           = var.folder_id
  network_id          = module.network.network_id
  subnet_ids          = module.network.subnet_ids
  subnet_cidrs        = module.network.subnet_cidrs
  kubernetes_version  = var.kubernetes_version
  release_channel     = local.env.release_channel
  regional_master     = local.env.regional_master
  api_allowed_cidrs   = var.admin_cidrs
  ssh_allowed_cidrs   = []
  node_groups         = local.env.node_groups
  deletion_protection = local.env.deletion_protection
  labels              = local.labels
}

module "storage" {
  source = "../../modules/storage"

  name          = local.name
  environment   = local.env.name
  folder_id     = var.folder_id
  bucket_prefix = "${var.bucket_prefix}-${local.env.short}"
  buckets       = local.env.buckets

  service_accounts = {
    # Обучение, дрифт-мониторинг, Airflow, MLflow
    mlops = { write = ["mlflow", "dvc", "reports"] }
    # Loki хранит чанки и индекс
    loki = { write = ["loki"] }
    # CI: модели из DVC при сборке образов, dvc.lock переобучения из reports
    ci = { read = ["dvc", "reports"] }
  }

  registry_pushers    = ["serviceAccount:${yandex_iam_service_account.ci.id}"]
  force_destroy       = !local.env.deletion_protection
  deletion_protection = local.env.deletion_protection
  labels              = local.labels
}

module "platform" {
  source = "../../modules/platform"

  name             = local.name
  folder_id        = var.folder_id
  enable_istio     = true
  ingress_ip       = module.network.ingress_ip
  ingress_replicas = local.env.ingress_replicas

  airflow = {
    enabled   = local.env.airflow_enabled
    dags_repo = var.git_repository_url
  }

  lockbox_secret_ids = merge(
    { for sa, id in module.storage.s3_secret_ids : "s3-${sa}" => id },
    {
      grafana  = module.monitoring.grafana_admin_secret_id
      app      = yandex_lockbox_secret.app.id
      alerting = yandex_lockbox_secret.alerting.id
    },
  )
  kms_key_ids = [module.storage.kms_key_id]

  depends_on = [module.kubernetes]
}

module "monitoring" {
  source = "../../modules/monitoring"

  name                    = local.name
  environment             = local.env.name
  folder_id               = var.folder_id
  kms_key_id              = module.storage.kms_key_id
  loki_bucket             = module.storage.bucket_names["loki"]
  loki_retention          = local.env.loki_retention
  prometheus_retention    = local.env.prometheus_retention
  prometheus_storage_size = local.env.prometheus_storage
  prometheus_replicas     = local.env.prometheus_replicas
  grafana_host            = "grafana.${var.domain}"
  grafana_allowed_cidrs   = var.admin_cidrs
  telegram_chat_id        = var.telegram_chat_id
  labels                  = local.labels

  depends_on = [module.kubernetes]
}

# Сервисный аккаунт GitHub Actions: push образов и деплой в кластер.
# Авторизованный ключ выпускается вручную (yc iam key create) и кладется в GitHub Secrets.
resource "yandex_iam_service_account" "ci" {
  name        = "${local.name}-ci"
  folder_id   = var.folder_id
  description = "GitHub Actions: сборка и деплой"
}

resource "yandex_resourcemanager_folder_iam_member" "ci" {
  for_each = toset(["k8s.viewer", "k8s.cluster-api.editor"])

  folder_id = var.folder_id
  role      = each.value
  member    = "serviceAccount:${yandex_iam_service_account.ci.id}"
}

# Секреты приложения и каналов алертинга заполняются вручную через консоль/yc,
# Terraform создает только контейнеры секретов.
resource "yandex_lockbox_secret" "app" {
  name                = "${local.name}-app"
  folder_id           = var.folder_id
  description         = "Секреты API: пароль Redis, токены"
  kms_key_id          = module.storage.kms_key_id
  deletion_protection = local.env.deletion_protection
  labels              = local.labels
}

resource "yandex_lockbox_secret" "alerting" {
  name                = "${local.name}-alerting"
  folder_id           = var.folder_id
  description         = "Вебхуки Alertmanager и токен Telegram-бота"
  kms_key_id          = module.storage.kms_key_id
  deletion_protection = local.env.deletion_protection
  labels              = local.labels
}
