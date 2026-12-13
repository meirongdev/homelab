# 大改动（发行版升级等）之前的启动卷全量备份，按名字声明。
# 加一个名字 + `just apply` = 打一份；从集合里删掉 + `just apply` = 删这份备份。
# 写在已提交的变量默认值里而不是开关变量：这样别人 apply 时不会因为没带开关就把还要用的备份删掉。
#
# 实例在跑时打的是崩溃一致的备份（时间点取在请求被接受的那一刻）。oracle 的 PVC 另有 restic 每天备到 106。
# Always Free 一共 5 份卷备份，用完就删。
#
# 回滚（未实测）：控制台 Block Storage → Boot Volume Backups → 这份 → Restore Boot Volume，
# 再到实例 → Boot volume → Replace boot volume 选刚恢复出的卷；公网 IP、VNIC、Tailscale 身份都留在实例上不变。
variable "boot_volume_backups" {
  description = "Named full backups of the instance boot volume to keep (Always Free: 5 volume backups in total)"
  type        = set(string)
  default     = ["pre-2604-20261213"]
}

resource "oci_core_boot_volume_backup" "manual" {
  for_each = var.boot_volume_backups

  boot_volume_id = oci_core_instance.k3s.boot_volume_id
  display_name   = each.key
  type           = "FULL"
}

output "boot_volume_backups" {
  description = "Manual boot volume backups: name → OCID"
  value       = { for name, b in oci_core_boot_volume_backup.manual : name => b.id }
}
