# © 2026 Massachusetts Institute of Technology 
# MIT License

from aws_cdk import (
    Duration,
    aws_batch as batch,
    aws_ec2 as ec2,
    aws_ecr_assets as ecr_assets,
    aws_ecs as ecs,
    aws_iam as iam,
    aws_kms as kms,
    aws_s3 as s3,
    Size,
    CfnOutput,
    RemovalPolicy,
    Stack,
)
from constructs import Construct

# Note this Stack depends on the VpcStack having been deployed to synthesize properly. You must first run 
# `cdk deploy VpcStack --profile YOUR_PROFILE` 
# to produce the artifacts that the C2RustStack identifies by name. 
class C2RustStack(Stack):

    def __init__(self, scope: Construct, construct_id: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)

        # VPC produced by VpcStack
        vpc = ec2.Vpc.from_lookup(self, "TractorVPC", vpc_name="VpcStack/tractor-vpc")
        vpc_private_subnets = vpc.select_subnets(subnet_type=ec2.SubnetType.PRIVATE_WITH_EGRESS)
        batch_subnets = ec2.SubnetSelection(subnets=vpc_private_subnets.subnets)

        # Input S3 bucket produced by VpcStack
        input_bucket = s3.Bucket.from_bucket_name(self, 'InputBucket', 'tractor-input-bucket')

        # Input S3 bucket key interface collected from alias name for adding permissions to IAM role
        input_bucket_key = kms.Alias.from_alias_name(self, 'InputBucketKey', 'alias/tractor-input-bucket-key')

        # Output S3 bucket key managed by AWS
        c2rust_output_bucket_key = kms.Key(self, "C2RustOutputBucketKey", alias="alias/tractor-c2rust-output-bucket-key",
                                    enable_key_rotation=True)

        output_bucket = s3.Bucket(
            self,
            "C2RustBucket",
            bucket_name="c2rust-output-bucket",
            versioned=True,
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            # NOTE: The policy applied to this bucket allows the CDK to destroy and clear your S3 buckets
            # To ensure the buckets must be manually deleted, change the policy to RETAIN.
            # removal_policy = RemovalPolicy.RETAIN,
            removal_policy=RemovalPolicy.DESTROY,
            auto_delete_objects=True,
            encryption=s3.BucketEncryption.KMS, # Use AWS-managed KMS keys
            encryption_key=c2rust_output_bucket_key,
            enforce_ssl=True, # Enforce SSL/TLS for all requests
        )

        # Create an IAM Role for the AWS Batch Jobs executed against the bucket
        execution_role = iam.Role(self, "BatchJobExecutionRole",
            assumed_by=iam.ServicePrincipal("ecs-tasks.amazonaws.com"), # For Fargate launch types
            managed_policies=[
                iam.ManagedPolicy.from_aws_managed_policy_name("service-role/AmazonECSTaskExecutionRolePolicy")
            ]
        )

        job_role = iam.Role(self, "BatchJobRole", assumed_by=iam.ServicePrincipal("ecs-tasks.amazonaws.com"))

        # TODO: Restrict permissions to specific keys? Kind of annoying to parameterize for batch jobs
        input_bucket.grant_read(job_role, "input/*")  # Read-only for objects in 'input/' prefix
        output_bucket.grant_write(job_role, "output/*") # Write-only for objects in 'output/' prefix
        c2rust_output_bucket_key.grant_encrypt(job_role)
        input_bucket_key.grant_decrypt(job_role)


        # Define a Fargate batch compute environment for translation jobs
        compute_environment = batch.FargateComputeEnvironment(
            self, "TranslationEnvironment",
            vpc=vpc,
            vpc_subnets=batch_subnets,
        )

        # Define a Fargate job queue for translation jobs
        job_queue = batch.JobQueue(self, "FargateJobQueue", job_queue_name="test-c2rust-job-queue")
        job_queue.add_compute_environment(
            compute_environment = compute_environment,
            order = 1,
        )

        # Build and push the container image from the local Dockerfile
        docker_image = ecr_assets.DockerImageAsset(
            self, "C2RustImage", directory="./examples/c2rust-docker/",
            platform=ecr_assets.Platform.LINUX_AMD64
        )

        # Define the Fargate container definition with an environment variable
        fargate_container = batch.EcsFargateContainerDefinition(
            self,
            "C2RustContainer",
            image=ecs.ContainerImage.from_docker_image_asset(docker_image),
            cpu=4,  # Minimum required for Fargate Batch 0.25
            memory=Size.mebibytes(16384),  # Minimum required for Fargate Batch 512
            execution_role=execution_role,
            job_role=job_role,
            #environment={"S3_KEY": ""} # The test parameter is the S3_KEY environment variable!
        )

        # Define the job definition
        batch.EcsJobDefinition(
            self,
            "C2RustJobDefinition",
            container=fargate_container,
            job_definition_name="test-c2rust-fargate-job",
            timeout=Duration.minutes(15),
        )
