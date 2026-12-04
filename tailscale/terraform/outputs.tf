output "homelab_authkey" {
  description = "Pre-auth key for homelab K3s node — read by k8s/ansible `just setup-tailscale` itself (never passed on a command line)"
  value       = tailscale_tailnet_key.homelab.key
  sensitive   = true
}

output "homelab_worker_authkey" {
  description = "Pre-auth key for the storage-106 k3s worker — read by k8s/ansible `just setup-tailscale-worker` itself (never passed on a command line)"
  value       = tailscale_tailnet_key.homelab_worker.key
  sensitive   = true
}

output "oracle_authkey" {
  description = "Pre-auth key for Oracle K3s node — read by cloud/oracle/ansible `just setup-tailscale` itself (never passed on a command line)"
  value       = tailscale_tailnet_key.oracle.key
  sensitive   = true
}
