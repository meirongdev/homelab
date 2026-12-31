# Terraform Import Guide

This document walks through importing the existing OCI resources into Terraform state.

> Since 2026-11-09 the state lives in R2 ([docs/reference/terraform-state.md](../../../docs/reference/terraform-state.md)),
> so a new machine does **not** need this — `just init` and it reads the remote state.
> Use this guide only if the R2 copy itself is lost. The `just import` recipe already
> goes through the backend-credential wrapper.

## Step 1: Collect OCIDs from OCI Console

Open **OCI Console** and collect the following OCIDs:

| Resource | Where to find it |
|----------|-----------------|
| **Instance OCID** | Compute > Instances > oracle-k3s > Instance Information |
| **VCN OCID** | Networking > Virtual Cloud Networks > (your VCN) |
| **Subnet OCID** | Networking > Virtual Cloud Networks > (your VCN) > Subnets |
| **Internet Gateway OCID** | Networking > Virtual Cloud Networks > (your VCN) > Internet Gateways |
| **Route Table OCID** | Networking > Virtual Cloud Networks > (your VCN) > Route Tables |
| **Security List OCID** | Networking > Virtual Cloud Networks > (your VCN) > Security Lists |
| **Image OCID** | Compute > Instances > oracle-k3s > Instance Information > Image |
| **Availability Domain** | Compute > Instances > oracle-k3s > Placement > Availability Domain |

## Step 2: Fill in terraform.tfvars

```bash
cp terraform.tfvars.example terraform.tfvars
# Edit terraform.tfvars with your actual values
```

## Step 3: Initialize Terraform

```bash
just init
```

## Step 4: Import all resources

```bash
# 六个参数按位置：VCN / 互联网网关 / 路由表 / 安全列表 / 子网 / 实例
just import \
  ocid1.vcn.oc1... \
  ocid1.internetgateway.oc1... \
  ocid1.routetable.oc1... \
  ocid1.securitylist.oc1... \
  ocid1.subnet.oc1... \
  ocid1.instance.oc1...
```

## Step 5: Review drift

```bash
just plan
```

Only cosmetic differences are expected (`display_name`, tags). Stop and fix `terraform.tfvars` first when you see:

- ☠️ **`must be replaced` / `forces replacement` on the instance**: applying destroys node0 and its `local-path`
  data. Never apply such a plan.
- ☠️ **any `shape_config` change**: the running shape is the default in `variables.tf` (2 OCPU / 12 GB).
  Make `ocpus` / `memory_gb` in `terraform.tfvars` match it. A1 has no spare capacity, so a resize is an outage that may not come back; see
  [oracle-k3s-shape-downsize.md](../../../docs/runbooks/oracle-k3s-shape-downsize.md).
- a `boot_volume_size_in_gbs` change: set `boot_volume_size_gb` to the real size.

If `boot_volume_backups` (`boot-volume-backups.tf`) is not empty, `just import` does not cover those backups:
import each one with `just tf import 'oci_core_boot_volume_backup.manual["<name>"]' <ocid>`.

## Step 6: Apply

```bash
just apply
```

Apply only once the plan shows nothing but the cosmetic differences above; the result must be a no-op for the
running instance. `just plan` afterwards should report no changes.
