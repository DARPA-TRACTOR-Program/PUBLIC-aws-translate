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
from constructs import Construct

# Note this Stack depends on the VpcStack having been deployed to synthesize properly. You must first run 
# `cdk deploy VpcStack --profile YOUR_PROFILE` 
# to produce the artifacts that the SelfHostLLMStack identifies by name. 

API_SERVER_IP = "10.0.3.100"

class SelfHostLLMStack(Stack):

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
        self_host_llm_output_bucket_key = kms.Key(self, "SelfHostLLMOutputBucketKey", alias="alias/tractor-self-host-llm-output-bucket-key",
                                          enable_key_rotation=True)

        output_bucket = s3.Bucket(
            self,
            "tractor-self-host-llm-bucket",
            bucket_name="tractor-self-host-llm-output-bucket",
            versioned=True,
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            # NOTE: The policy applied to this bucket allows the CDK to destroy and clear your S3 buckets
            # To ensure the buckets must be manually deleted, change the policy to RETAIN.
            # removal_policy = RemovalPolicy.RETAIN,
            removal_policy = RemovalPolicy.DESTROY,
            auto_delete_objects = True,
            encryption=s3.BucketEncryption.KMS, # Use AWS-managed KMS keys
            encryption_key=self_host_llm_output_bucket_key,
            enforce_ssl=True, # Enforce SSL/TLS for all requests
        )

        # Create an IAM Role for the AWS Batch Jobs executed against the bucket
        execution_role = iam.Role(self, "SelfHostLLMBatchJobExecutionRole",
            assumed_by=iam.ServicePrincipal("ecs-tasks.amazonaws.com"), # For Fargate launch types
            managed_policies=[
                iam.ManagedPolicy.from_aws_managed_policy_name("service-role/AmazonECSTaskExecutionRolePolicy")
            ]
        )

        job_role = iam.Role(self, "SelfHostLLMBatchJobRole", assumed_by=iam.ServicePrincipal("ecs-tasks.amazonaws.com"))

        # TODO: Restrict permissions to specific keys? Kind of annoying to parameterize for batch jobs
        input_bucket.grant_read(job_role, "input/*")  # Read-only for objects in 'input/' prefix
        output_bucket.grant_write(job_role, "output/*") # Write-only for objects in 'output/' prefix
        self_host_llm_output_bucket_key.grant_encrypt(job_role)
        input_bucket_key.grant_decrypt(job_role)

        # Build and push the container image from the local Dockerfile
        docker_image = ecr_assets.DockerImageAsset(
            self, "SelfHostLLMImage", directory="./examples/llm-docker/",
            platform=ecr_assets.Platform.LINUX_AMD64
        )
        image=ecs.ContainerImage.from_docker_image_asset(docker_image),

        # Define the Fargate container definition with an environment variable
        fargate_container = batch.EcsFargateContainerDefinition(
            self,
            "SelfHostLLMContainer",
            image=ecs.ContainerImage.from_docker_image_asset(docker_image),
            cpu=4,  # Minimum required for Fargate Batch 0.25
            memory=Size.mebibytes(16384),  # Minimum required for Fargate Batch 512
            execution_role=execution_role,
            job_role=job_role,
            environment={
                # Route container back api server [in this stack].  See api_server_ec2 below
                "OPENAI_BASE_URL": f"http://{API_SERVER_IP}:8000/v1",
                # Hard code placeholder value API key.
                # Specify via "enviroment" argument instead of "secret" because
                # value is inlined here instead of being in AWS Secrets Manager
                "OPENAI_API_KEY": "this_is_ignored",
                # Override default "gpt-5"
                "OPENAI_MODEL": "openai/gpt-oss-20b",
            },
        )

        # Define the job definition
        batch.EcsJobDefinition(
            self,
            "SelfHostLLMJobDefinition",
            container=fargate_container,
            job_definition_name="test-self-host-llm-fargate-job",
            timeout=Duration.minutes(15),
        )

        # Set up networking rules
        security_group: ec2.SecurityGroup = self.define_security_group(vpc)

        # Define a Fargate batch compute environment for translation jobs
        compute_environment = batch.FargateComputeEnvironment(
            self, "SelfHostLLMTranslationEnvironment",
            vpc=vpc,
            vpc_subnets=batch_subnets,
            security_groups=[security_group]
        )

        # Define a Fargate job queue for translation jobs
        job_queue = batch.JobQueue(self, "SelfHostLLMFargateJobQueue", job_queue_name="test-self-host-llm-job-queue")
        job_queue.add_compute_environment(
            compute_environment = compute_environment,
            order = 1,
        )

        # Set up API server
        self.define_api_server_ec2(vpc, security_group, batch_subnets)

    def define_security_group(self, vpc: ec2.IVpc) -> ec2.SecurityGroup:
        """Define security group [to enforce networking rules]"""

        # Create a Security Group
        security_group = ec2.SecurityGroup(self, "SelfHostLLMSecurityGroup",
            vpc=vpc,
            security_group_name="tractor-self-hosted-sg",
            description="Security Group for self-hosted LLM",
            allow_all_outbound=False) # Initially deny all outbound

        # Allow HTTPS Outbound
        security_group.add_egress_rule(
            peer=ec2.Peer.any_ipv4(),
            connection=ec2.Port.tcp(443),
            description="Allow outbound HTTPS traffic"
        )

        # Allow inbound traffic on port 8000 from the VPC
        # security_group.add_ingress_rule(
        #     ec2.Peer.ipv4(vpc.vpc_cidr_block),
        #     ec2.Port.tcp(8000),
        #     "Allow HTTP access from VPC subnet"
        # )

        # Allow batch jobs to reach the EC2 hosting the LLM
        security_group.add_ingress_rule(
            security_group,
            ec2.Port.tcp(8000),
            "Allow HTTP access from VPC subnet"
        )

        security_group.add_ingress_rule(
            security_group,
            ec2.Port.tcp(22),
            "Allow SSH access from security group"
        )

        security_group.add_egress_rule(
            security_group,
            ec2.Port.tcp(22),
            "Allow SSH access to security group"
        )

        security_group.add_egress_rule(
            peer=ec2.Peer.ipv4(f"{API_SERVER_IP}/32"),
            connection=ec2.Port.tcp(8000),
            description=f"Allow outbound to {API_SERVER_IP} on port 8000 for self-hosted LLM"
        )

        return security_group

    def define_api_server_ec2(self, vpc: ec2.IVpc, security_group: ec2.SecurityGroup, batch_subnets: ec2.SubnetSelection) -> ec2.Instance:
        """ Define API server (EC2 instance)"""

        # Create the EC2 Instance Connect Endpoint
        eic_endpoint = ec2.CfnInstanceConnectEndpoint(
            self, "EICEndpoint-SelfHost",
            subnet_id=vpc.private_subnets[1].subnet_id,  # Choose a subnet for the endpoint
            security_group_ids=[security_group.security_group_id],
            preserve_client_ip=False, 
        )

        user_data_script = """#!/bin/bash
            yum update -y
            python3 -m pip install --upgrade pip
            pip install uv
            uv venv --python 3.12 --seed
            source .venv/bin/activate
            uv pip install vllm --torch-backend=auto
            vllm serve openai/gpt-oss-20b --host 0.0.0.0 --port 8000
        """

        user_data = ec2.UserData.custom(user_data_script)

        machine_image = ec2.MachineImage.generic_linux({
            self.region: "ami-08f51097230c03eec" # Deep Learning Base OSS Nvidia Driver GPU AMI published 2025-09-24
        })

        root_volume = ec2.BlockDevice(
            device_name="/dev/xvda",
            volume=ec2.BlockDeviceVolume.ebs(
                volume_size=100,  # desired size in GiB
                volume_type=ec2.EbsDeviceVolumeType.GP3, # gp3 is the recommended default
                delete_on_termination=True
            ),
        )

        # Define the EC2 instance
        # This is the main VM serving the LLM that API calls will hit
        api_server_ec2 = ec2.Instance(
            self, "SelfHostedLLM",
            vpc=vpc,
            vpc_subnets=batch_subnets,
            instance_type=ec2.InstanceType("g6.xlarge"),
            machine_image=machine_image,
            security_group=security_group,
            user_data=user_data,
            availability_zone="us-gov-east-1b",
            private_ip_address=API_SERVER_IP,
            block_devices=[root_volume]

        )

        return api_server_ec2
