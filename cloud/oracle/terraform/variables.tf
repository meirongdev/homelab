# --- OCI Provider Credentials ---

variable "tenancy_ocid" {
  description = "OCI tenancy OCID"
  type        = string
}

variable "user_ocid" {
  description = "OCI user OCID"
  type        = string
}

variable "fingerprint" {
  description = "OCI API key fingerprint"
  type        = string
}

variable "private_key_path" {
  description = "Path to OCI API private key file (e.g., ~/.oci/oci_api_key.pem)"
  type        = string
}

variable "region" {
  description = "OCI region identifier (e.g., ap-osaka-1, ap-sydney-1, us-ashburn-1)"
  type        = string
}

# --- Compartment & Availability ---

variable "compartment_ocid" {
  description = "OCI compartment OCID (use tenancy OCID for root compartment)"
  type        = string
}

variable "availability_domain" {
  description = "OCI availability domain name (e.g., lFTz:AP-OSAKA-1-AD-1). Get from OCI Console."
  type        = string
}

# --- Network Configuration ---

variable "vcn_display_name" {
  description = "Display name for the VCN"
  type        = string
  default     = "k3s-vcn"
}

variable "vcn_cidr" {
  description = "CIDR block for the VCN (must match existing VCN if importing)"
  type        = string
  default     = "10.0.0.0/16"
}

variable "subnet_display_name" {
  description = "Display name for the public subnet"
  type        = string
  default     = "k3s-public-subnet"
}

variable "subnet_cidr" {
  description = "CIDR block for the public subnet (must match existing subnet if importing)"
  type        = string
  default     = "10.0.1.0/24"
}

# --- Instance Configuration ---

variable "instance_display_name" {
  description = "Display name for the K3s compute instance"
  type        = string
  default     = "oracle-k3s"
}

variable "instance_hostname" {
  description = "Hostname label for the instance (used for OCI internal DNS)"
  type        = string
  default     = "oracle-k3s"
}

variable "ubuntu_version" {
  description = "重建实例时用的 Ubuntu 版本：取该版本 Canonical 最新的 aarch64 平台镜像（main.tf 的 data.oci_core_images.ubuntu）。只影响新建，现有实例原地升级。"
  type        = string
  default     = "26.04"
}

variable "instance_image_ocid" {
  description = "可选：钉死某一份镜像的 OCID，覆盖 ubuntu_version 的自动选取。留空 = 自动选。"
  type        = string
  default     = ""
}

# 2026-08-05: 4 OCPU / 24GB → 2 / 12（vendor 回收资源）。Free Tier 上限仍是 4/24，
# 这里的 default 记录**实际在跑的形状**——terraform.tfvars 是 gitignored 的，
# 不在这里写死就没有任何进 git 的记录。
# ⚠️ 缩回去不保证做得到：ap-osaka-1 的 A1 长期没容量，涨回 4/24 可能连续数天
#    "Out of host capacity"。缩容前置条件与回滚见
#    docs/runbooks/oracle-k3s-shape-downsize.md。
variable "ocpus" {
  description = "Number of OCPUs for VM.Standard.A1.Flex (Free Tier max: 4; running 2 since 2026-08-05)"
  type        = number
  default     = 2
}

variable "memory_gb" {
  description = "Memory in GB for VM.Standard.A1.Flex (Free Tier max: 24; running 12 since 2026-08-05)"
  type        = number
  default     = 12
}

variable "boot_volume_size_gb" {
  description = "Boot volume size in GB (Free Tier max: 200)"
  type        = number
  default     = 200
}

variable "ssh_public_key" {
  description = "SSH public key content for instance access (e.g., contents of ~/.ssh/vgio.pub)"
  type        = string
  sensitive   = true
}
