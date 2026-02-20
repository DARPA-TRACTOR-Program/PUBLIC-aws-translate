# © 2026 Massachusetts Institute of Technology 
# MIT License

from aws_cdk import (
    # Duration,
    aws_batch as batch,
    aws_ec2 as ec2,
    aws_ecr_assets as ecr_assets,
    aws_ecs as ecs,
    aws_iam as iam,
    aws_kms as kms,
    aws_networkfirewall as networkfirewall,
    aws_s3 as s3,
    Size,
    CfnOutput,
    RemovalPolicy,
    Stack,
)
from constructs import Construct

class VpcStack(Stack):

    def __init__(self, scope: Construct, construct_id: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)

        # Defines the VPC and private subnet
        vpc = ec2.Vpc(self, "tractor-vpc",
            max_azs=2,
            subnet_configuration=[
                ec2.SubnetConfiguration(
                    name="Public",
                    subnet_type=ec2.SubnetType.PUBLIC,
                    cidr_mask=24
                ),
                ec2.SubnetConfiguration(
                    name="Private",
                    subnet_type=ec2.SubnetType.PRIVATE_WITH_EGRESS, # NAT Gateway will be created automatically
                    cidr_mask=24
                )
            ]
        )

        # Create a Security Group
        security_group = ec2.SecurityGroup(self, "MySecurityGroup",
            vpc=vpc,
            security_group_name="tractor-sg",
            description="Security Group to restrict outbound access for containers",
            allow_all_outbound=False) # Initially deny all outbound
        
        # Allow HTTPS Outbound
        # Note: We will need to know what hosts you need to be able to contact to open up connections to externally hosted LLMs!
        security_group.add_egress_rule(
            peer=ec2.Peer.any_ipv4(),
            connection=ec2.Port.tcp(443),
            description="Allow outbound HTTPS traffic"
        )

        # Create AWS managed KMS key
        input_bucket_key = kms.Key(self, "InputBucketKey", alias="alias/tractor-input-bucket-key",
                          enable_key_rotation=True)

        # Create an S3 bucket to store the input C programs for translation
        bucket = s3.Bucket(
            self,
            "InputBucket",
            bucket_name="tractor-input-bucket",  # S3 bucket name must be globally unique
            versioned=True,
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            # NOTE: The policy applied to this bucket allows the CDK to destroy and clear your S3 buckets
            # To ensure the buckets must be manually deleted, change the policy to RETAIN.
            #removal_policy = RemovalPolicy.RETAIN,
            removal_policy = RemovalPolicy.DESTROY,
            auto_delete_objects = True,
            encryption=s3.BucketEncryption.KMS,
            encryption_key=input_bucket_key, # Use KMS key created above
            enforce_ssl=True, # Enforce SSL/TLS for all requests
        )