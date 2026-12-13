output "instance_public_ip" {
  description = "Public IP address of the K3s instance"
  value       = oci_core_instance.k3s.public_ip
}

output "rebuild_image" {
  description = "Image a rebuilt instance would boot (the running one is not touched by changing it)"
  value       = var.instance_image_ocid != "" ? var.instance_image_ocid : data.oci_core_images.ubuntu.images[0].display_name
}

output "instance_ocid" {
  description = "OCID of the K3s instance"
  value       = oci_core_instance.k3s.id
}

output "vcn_id" {
  description = "OCID of the VCN"
  value       = oci_core_vcn.main.id
}

output "subnet_id" {
  description = "OCID of the public subnet"
  value       = oci_core_subnet.public.id
}
