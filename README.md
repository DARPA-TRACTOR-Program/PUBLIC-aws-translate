DISTRIBUTION STATEMENT A. Approved for public release. Distribution is unlimited.

This material is based upon work supported by the Under Secretary of War for
Research and Engineering under Air Force Contract No. FA8702-15-D-0001 or
FA8702-25-D-B002. Any opinions, findings, conclusions or recommendations
expressed in this material are those of the author(s) and do not necessarily
reflect the views of the Under Secretary of War for Research and Engineering.
 
© 2026 Massachusetts Institute of Technology.

The software/firmware is provided to you on an As-Is basis Delivered to the
U.S. Government with Unlimited Rights, as defined in DFARS Part 252.227-7013 or
7014 (Feb 2014). Notwithstanding any copyright notice, U.S. Government rights
in this work are defined by DFARS 252.227-7013 or DFARS 252.227-7014 as
detailed above. 

<!-- START doctoc generated TOC please keep comment here to allow auto update -->
<!-- DON'T EDIT THIS SECTION, INSTEAD RE-RUN doctoc TO UPDATE -->

- [CDK for TRACTOR Translation Testing](#cdk-for-tractor-translation-testing)
  - [Prerequisites](#prerequisites)
  - [Deploying the VPC and Input S3 Bucket](#deploying-the-vpc-and-input-s3-bucket)
    - [Renaming S3 Buckets](#renaming-s3-buckets)
    - [Deploying the VpcStack](#deploying-the-vpcstack)
    - [Populating S3 Bucket Inputs](#populating-s3-bucket-inputs)
  - [Deploying the C2RustStack Example](#deploying-the-c2ruststack-example)
    - [Executing a Batch job](#executing-a-batch-job)
    - [Retrieving Results](#retrieving-results)
    - [Executing batch job for all test cases](#executing-batch-job-for-all-test-cases)
  - [Adding New Stacks and Translators](#adding-new-stacks-and-translators)
  - [Troubleshooting](#troubleshooting)

<!-- END doctoc generated TOC please keep comment here to allow auto update -->


# CDK for TRACTOR Translation Testing

This repository contains AWS CDK written in Python to produce a VPC, S3 buckets, and a Batch deployment pipeline which executes translation containers as Fargate tasks.
We include a `VpcStack` which sets up both a VPC in which our jobs will run and a bucket to store the test cases from the `Test-Corpus` repository.
We also include instrumentation to deploy a job queue for submitting translation jobs using C2Rust to AWS in `examples/C2RustStack`.
The `VpcStack` needs to be synthesized and deployed prior to synthesizing `C2RustStack`.

## Prerequisites
- Packages: awscli, nodejs, npm, python3, pip
- aws-cdk (command line tool `cdk` installed via npm, you can alternatively run `npx aws-cdk` without installing)

## Deploying the VPC and Input S3 Bucket 
You must configure your environment to provide AWS credentials for your own AWS account. 
You should be able to verify you are configured to connect to AWS using a provided profile using the command:
```
aws sts get-caller-identity --profile YOUR_PROFILE
```

You can set the `AWS_PROFILE` environment variable to avoid having to designate a profile when running `aws` or `cdk` commands.

This project is set up by AWS CDK like a standard Python project.  

Create a virtualenv:
```
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Check to ensure you have cloned the submodule containing the C2Rust example. If you have not, you can do so by running
```
git submodule update --init
```

### Renaming S3 Buckets

S3 buckets are globally unique in each AWS partition (e.g. `aws`, `aws-us-gov`) and cannot collide with existing bucket names. You should prefix the bucket names in [vpc_stack.py](vpc_stack/vpc_stack.py) and [c2rust_stack.py](examples/c2rust_stack/c2rust_stack.py), perhaps with your AWS account number or the name of your team. 

### Deploying the VpcStack

At this point you can now synthesize the CloudFormation template for the VpcStack.

```
cdk synth VpcStack --profile YOUR_PROFILE
```

This command will produce the CloudFormation which will deploy the changes to your AWS account.
To deploy, you can run:
```
cdk deploy VpcStack --profile YOUR_PROFILE
```

Note that the VPC is configured to disallow external network communications from the containers as the C2Rust demo does not require external connectivity to any resources.
If your container does, you will need to modify the `VpcStack` to allow external connections to the resources you require.
During our testing, we will configure the VPC to allow connections only to those resources (e.g. LLM API endpoints) that performers explicitly request access to for their workflows.

### Populating S3 Bucket Inputs

We provide a packaging script which will archive and collect test cases as tgz archives. 
See the associated [README](scripts/package/README.md) for more information on its use.
The commands below will copy all of the `Public-Tests` when provided the directory of the `Test-Corpus` as the root.

```
python3 scripts/package/package.py --root Test-Corpus -s Public-Tests -o /tmp/corpus
```

Once you've collected your archives, you can populate your S3 bucket with the following AWS CLI command (modifying the name of the bucket to match yours)
This will sync the tests to the input/ namespace in the S3 bucket produced by the `VpcStack`.

```
cd /tmp/corpus
aws s3 sync Public-Tests/ s3://tractor-input-bucket/input/Public-Tests --profile YOUR_PROFILE
```

## Deploying the C2RustStack Example

After the `VpcStack` is deployed, we also provide an example translator container stack which, when invoked with the appropriate environment variables, will download a specified test from the S3 bucket, run C2Rust to translate it, and upload the result to an output S3 bucket.
The C2Rust container itself is included as a submodule. To ensure it is pulled, you can run `git submodule update --init`.

The `C2RustStack` will build and upload an image to AWS which will be deployed on Fargate with AWS Batch. We do not create any EC2 instances in this process, we just deploy the containers to AWS to execute the job and relinquish the resources when the task is completed.
Similar to the `VpcStack`, you can deploy the `C2RustStack` with `cdk deploy C2RustStack --profile YOUR_PROFILE`.

The Docker container is instrumented with a Python script which leverages the `boto3` library to interact with S3. The jobs produced by the `C2RustStack` are configured to provide the container with an IAM role which allows it to interact with S3, so no credentials need to be provided within the container itself. The S3 wrapper script sets the environment variables `S3_INPUT_BUCKET` and `S3_OUTPUT_BUCKET`. You can modify these values in your local deployment to match your bucket names by editing the script `examples/c2rust-docker/s3_wrapper.py`.

### Executing a Batch job
After the job queue is created on AWS, you can deploy translation jobs to the queue with the AWS CLI. The example below assumes you modified the `S3_INPUT_BUCKET` and `S3_OUTPUT_BUCKET` variables above. In this case, the only required argument for the example is the `S3_KEY`. This parameter indicates which of the test case archives should be pulled and translated in the Docker container. If you did not specify the buckets in the `s3_wrapper.py` script, you should specify the bucket environment variables in the container overrides in the command below as well.
```
aws batch submit-job --job-name c2rust-translate-test \
--job-queue test-c2rust-job-queue \
--job-definition test-c2rust-fargate-job \
--container-overrides '{"environment": [{"name": "S3_KEY", "value": "Public-Tests/B01_synthetic/001_helloworld.tar.gz"}]}' \
--profile YOUR_PROFILE
```

You can run multiple concurrent jobs on different test cases by simply changing the value of the `S3_KEY` in the command and running it again.

### Retrieving Results
After the job is complete, you can collect the results from S3 using the AWS CLI as follows and store it in the local directory as `translated_rust.tar.gz`.
```
aws s3 cp s3://c2rust-output-bucket/output/${S3_KEY} ./translated_rust.tar.gz
```

### Executing batch job for all test cases

The `gen_load.sh` script submits multiple batch jobs covering all test cases.
It assumes that [jq](https://jqlang.org/download/) is already installed.

[`scripts/batch_run/gen_load.sh llm`](scripts/batch_run/gen_load.sh) will:
* Delete the output bucket for the `llm` translator
* Run `aws batch submit-job` for each test case in the input bucket
* Wait for all jobs to finish
* Write *.json files summarizing the job results
* Output some aws commands that you can run to get the results \[like logs\]

Replace `llm` with `c2rust`, etc for other translators.

To tweak `gen_load.sh` to:
* _not_ delete output bucket for llm outputs
* just run 2 test cases

apply the patch
```diff
index 3ebeb57..503301b 100755
--- a/scripts/batch_run/gen_load.sh
+++ b/scripts/batch_run/gen_load.sh
@@ -106,12 +106,12 @@ show_aws_logs() {

 # Delete old results

-aws s3 rm --recursive $OUTPUT_S3_KEY
+# aws s3 rm --recursive $OUTPUT_S3_KEY

 # Find test cases [for translator]
 # One entry per test case (e.g., Public-Tests/B01_organic/bin2hex_lib.tar.gz ...)
-TEST_KEYS=$(aws s3 ls --recursive s3://tractor-input-bucket/input/Public-Tests/ | awk '{print $NF}' | sed -e 's#^input/##' | tr '\n' ' ')
-# TEST_KEYS=$(aws s3 ls --recursive s3://tractor-input-bucket/input/Public-Tests/ | awk '{print $NF}' | sed -e 's#^input/##' | head -2)
+# TEST_KEYS=$(aws s3 ls --recursive s3://tractor-input-bucket/input/Public-Tests/ | awk '{print $NF}' | sed -e 's#^input/##' | tr '\n' ' ')
+TEST_KEYS=$(aws s3 ls --recursive s3://tractor-input-bucket/input/Public-Tests/ | awk '{print $NF}' | sed -e 's#^input/##' | head -2)

 log_it "PROJECT=$PROJECT"
 log_it "OUTPUT_S3_KEY=$OUTPUT_S3_KEY"
```


## Adding New Stacks and Translators

The top level [app.py](app.py) defines the Stacks which are available to deploy using CDK.
If you want to deploy your own translator, you can copy the `C2RustStack` and modify it to deploy your own Docker container.
Other than renaming elements, you will need to modify the following code to point to a directory containing your container:
```
# Build and push the container image from the local Dockerfile
docker_image = ecr_assets.DockerImageAsset(
    self, "C2RustImage", directory="./examples/c2rust-docker/"
)
```

For now, we assume your Dockerfile will behave according to the documentation in the [C2Rust example](https://github.com/DARPA-TRACTOR-Program/c2rust-docker/blob/main/README.md) and leverage our Python entrypoint to communicate with S3.
As stated earlier, you might need to open up the security group to allow external connectivity to an externally-hosted LLM.

## Troubleshooting

If you get an error indicating that there is no Dockerfile at `C2RustStack/C2RustImage`, you probably have not cloned the submodule containing the example.

If you did not prefix the names of the S3 buckets produced in your account, you might collide with an S3 bucket of the same name produced by another AWS account. Add a unique prefix to avoid these collisions.

If you tear down your `VPCStack`, you might find that the `C2RustStack` has cached the old VPC information and will fail to find the VPC. You can clear the local context and redeploy from scratch with the command:

``` 
cdk context --clear
```
