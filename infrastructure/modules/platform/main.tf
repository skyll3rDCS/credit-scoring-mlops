# Платформенные компоненты кластера: ingress-контроллер, сервисная сеть Istio
# (canary/blue-green/shadow) и External Secrets Operator для секретов из Lockbox.

resource "helm_release" "istio_base" {
  count = var.enable_istio ? 1 : 0

  name             = "istio-base"
  namespace        = "istio-system"
  create_namespace = true
  repository       = "https://istio-release.storage.googleapis.com/charts"
  chart            = "base"
  version          = var.chart_versions.istio
  atomic           = true
}

# CNI-плагин настраивает iptables вместо init-контейнера с NET_ADMIN, поэтому
# поды с sidecar проходят Pod Security Standard "restricted".
resource "helm_release" "istio_cni" {
  count = var.enable_istio ? 1 : 0

  name       = "istio-cni"
  namespace  = "istio-system"
  repository = "https://istio-release.storage.googleapis.com/charts"
  chart      = "cni"
  version    = var.chart_versions.istio
  atomic     = true

  depends_on = [helm_release.istio_base]
}

resource "helm_release" "istiod" {
  count = var.enable_istio ? 1 : 0

  name       = "istiod"
  namespace  = "istio-system"
  repository = "https://istio-release.storage.googleapis.com/charts"
  chart      = "istiod"
  version    = var.chart_versions.istio
  timeout    = 600
  atomic     = true

  values = [file("${path.module}/values/istiod.yaml")]

  depends_on = [helm_release.istio_cni]
}

resource "helm_release" "cert_manager" {
  name             = "cert-manager"
  namespace        = "cert-manager"
  create_namespace = true
  repository       = "https://charts.jetstack.io"
  chart            = "cert-manager"
  version          = var.chart_versions.cert_manager
  timeout          = 600
  atomic           = true

  set = [
    { name = "crds.enabled", value = "true" },
    { name = "prometheus.servicemonitor.enabled", value = "true" },
  ]
}

resource "helm_release" "ingress_nginx" {
  name             = "ingress-nginx"
  namespace        = "ingress-nginx"
  create_namespace = true
  repository       = "https://kubernetes.github.io/ingress-nginx"
  chart            = "ingress-nginx"
  version          = var.chart_versions.ingress_nginx
  timeout          = 600
  atomic           = true

  values = [templatefile("${path.module}/values/ingress-nginx.yaml.tftpl", {
    load_balancer_ip = var.ingress_ip
    replicas         = var.ingress_replicas
    istio_sidecar    = var.enable_istio
  })]

  depends_on = [helm_release.istiod]
}

resource "helm_release" "external_secrets" {
  name             = "external-secrets"
  namespace        = "external-secrets"
  create_namespace = true
  repository       = "https://charts.external-secrets.io"
  chart            = "external-secrets"
  version          = var.chart_versions.external_secrets
  timeout          = 600
  atomic           = true

  set = [
    { name = "installCRDs", value = "true" },
    { name = "serviceMonitor.enabled", value = "true" },
  ]
}

# Airflow для DAG переобучения: KubernetesExecutor, DAG из репозитория через
# git-sync. Задачи DAG - поды в namespace mlops (RBAC: mlops/airflow-rbac.yaml).
resource "helm_release" "airflow" {
  count = var.airflow.enabled ? 1 : 0

  name             = "airflow"
  namespace        = "airflow"
  create_namespace = true
  repository       = "https://airflow.apache.org"
  chart            = "airflow"
  version          = var.chart_versions.airflow
  timeout          = 900

  values = [templatefile("${path.module}/values/airflow.yaml.tftpl", {
    airflow_version = var.airflow.version
    dags_repo       = var.airflow.dags_repo
    dags_branch     = var.airflow.dags_branch
  })]
}

# Сервисный аккаунт ESO читает только перечисленные секреты Lockbox.
# Авторизованный ключ создается скриптом scripts/bootstrap-eso.sh вне Terraform,
# чтобы приватный ключ не оказался в state.
resource "yandex_iam_service_account" "eso" {
  name        = "${var.name}-eso"
  folder_id   = var.folder_id
  description = "External Secrets Operator: чтение Lockbox"
}

resource "yandex_lockbox_secret_iam_member" "eso" {
  for_each = var.lockbox_secret_ids

  secret_id = each.value
  role      = "lockbox.payloadViewer"
  member    = "serviceAccount:${yandex_iam_service_account.eso.id}"
}

resource "yandex_kms_symmetric_key_iam_member" "eso" {
  for_each = toset(var.kms_key_ids)

  symmetric_key_id = each.value
  role             = "kms.keys.decrypter"
  member           = "serviceAccount:${yandex_iam_service_account.eso.id}"
}
