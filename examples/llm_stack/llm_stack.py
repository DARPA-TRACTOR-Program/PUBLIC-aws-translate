# © 2026 Massachusetts Institute of Technology 
# MIT License

from aws_cdk import CfnOutput, Duration, RemovalPolicy, Size, Stack
from aws_cdk import aws_batch as batch
from aws_cdk import aws_ec2 as ec2
from aws_cdk import aws_ecr_assets as ecr_assets
from aws_cdk import aws_ecs as ecs
from aws_cdk import aws_iam as iam
from aws_cdk import aws_kms as kms
from aws_cdk import aws_s3 as s3
from aws_cdk import aws_secretsmanager as secretsmanager
from aws_cdk.aws_secretsmanager import ISecret
from constructs import Construct


# Note this Stack depends on the VpcStack having been deployed to synthesize properly. You must first run 
# `cdk deploy VpcStack --profile YOUR_PROFILE` 
# to produce the artifacts that the LLMStack identifies by name. 
class LLMStack(Stack):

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
        llm_output_bucket_key = kms.Key(self, "LLMOutputBucketKey", alias="alias/tractor-llm-output-bucket-key",
                                    enable_key_rotation=True)


        output_bucket = s3.Bucket(
            self,
            "tractor-llm-bucket",
            bucket_name="tractor-llm-output-bucket",
            versioned=True,
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            # NOTE: The policy applied to this bucket allows the CDK to destroy and clear your S3 buckets
            # To ensure the buckets must be manually deleted, change the policy to RETAIN.
            # removal_policy = RemovalPolicy.RETAIN,
            removal_policy = RemovalPolicy.DESTROY,
            auto_delete_objects = True,
            encryption=s3.BucketEncryption.KMS, # Use AWS-managed KMS keys
            encryption_key=llm_output_bucket_key,
            enforce_ssl=True, # Enforce SSL/TLS for all requests
        )

        # Create an IAM Role for the AWS Batch Jobs executed against the bucket
        execution_role = iam.Role(self, "LLMBatchJobExecutionRole",
            assumed_by=iam.ServicePrincipal("ecs-tasks.amazonaws.com"), # For Fargate launch types
            managed_policies=[
                iam.ManagedPolicy.from_aws_managed_policy_name("service-role/AmazonECSTaskExecutionRolePolicy")
            ]
        )

        job_role = iam.Role(self, "LLMBatchJobRole", assumed_by=iam.ServicePrincipal("ecs-tasks.amazonaws.com"))

        # TODO: Restrict permissions to specific keys? Kind of annoying to parameterize for batch jobs
        input_bucket.grant_read(job_role, "input/*")  # Read-only for objects in 'input/' prefix
        output_bucket.grant_write(job_role, "output/*") # Write-only for objects in 'output/' prefix
        llm_output_bucket_key.grant_encrypt(job_role)
        input_bucket_key.grant_decrypt(job_role)

        # Define a Fargate batch compute environment for translation jobs
        compute_environment = batch.FargateComputeEnvironment(
            self, "LLMTranslationEnvironment",
            vpc=vpc,
            vpc_subnets=batch_subnets,
        )

        # Define a Fargate job queue for translation jobs
        job_queue = batch.JobQueue(self, "LLMFargateJobQueue", job_queue_name="test-llm-job-queue")
        job_queue.add_compute_environment(
            compute_environment = compute_environment,
            order = 1,
        )

        # Build and push the container image from the local Dockerfile
        docker_image = ecr_assets.DockerImageAsset(
            self, "LLMImage", directory="./examples/llm-docker/",
            platform=ecr_assets.Platform.LINUX_AMD64
        )

        secret_api_keys: ISecret = secretsmanager.Secret.from_secret_name_v2(
            self, "LLMSecretApiKeys", "llm/apikeys"
        )

        secret_api_keys.grant_read(job_role)

        # Define the Fargate container definition with an environment variable
        fargate_container = batch.EcsFargateContainerDefinition(
            self,
            "LLMContainer",
            image=ecs.ContainerImage.from_docker_image_asset(docker_image),
            cpu=4,  # Minimum required for Fargate Batch 0.25
            memory=Size.mebibytes(16384),  # Minimum required for Fargate Batch 512
            execution_role=execution_role,
            job_role=job_role,
            # Expose secret manager API keys to container as env vars
            secrets={
                # NB: If you omit the field argument, env var will be set to JSON containing all fields
                # re: https://github.com/DARPA-TRACTOR-Program/llm-docker/blob/c8d3fbf/naive.py#L33
                "OPENAI_API_KEY": batch.Secret.from_secrets_manager(secret_api_keys, "openai_api_key")
            }
            #environment={"S3_KEY": ""} # The test parameter is the S3_KEY environment variable!
        )

        # Define the job definition
        batch.EcsJobDefinition(
            self,
            "LLMJobDefinition",
            container=fargate_container,
            job_definition_name="test-llm-fargate-job",
            timeout=Duration.minutes(15),
        )
