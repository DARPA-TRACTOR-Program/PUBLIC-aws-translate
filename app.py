# © 2026 Massachusetts Institute of Technology 
# MIT License

#!/usr/bin/env python3
import os

import aws_cdk as cdk

from vpc_stack.vpc_stack import VpcStack
from examples.c2rust_stack.c2rust_stack import C2RustStack
from examples.llm_stack.llm_stack import LLMStack
from examples.self_host_llm_stack.self_host_llm_stack import SelfHostLLMStack

###########################
## Core Dependency Stack ##
###########################

app = cdk.App()

VpcStack(app, "VpcStack",
    env=cdk.Environment(account=os.getenv('CDK_DEFAULT_ACCOUNT'), region=os.getenv('CDK_DEFAULT_REGION')))

################################
## Example Translation Stacks ##
################################

C2RustStack(app, "C2RustStack",
     # AWS Account and Region are supplied by the current CLI configuration.
     env=cdk.Environment(account=os.getenv('CDK_DEFAULT_ACCOUNT'), region=os.getenv('CDK_DEFAULT_REGION')))

LLMStack(app, "LLMStack",
    # AWS Account and Region are supplied by the current CLI configuration.
    env=cdk.Environment(account=os.getenv('CDK_DEFAULT_ACCOUNT'), region=os.getenv('CDK_DEFAULT_REGION')))

SelfHostLLMStack(app, "SelfHostLLMStack",
    env=cdk.Environment(account=os.getenv('CDK_DEFAULT_ACCOUNT'), region=os.getenv('CDK_DEFAULT_REGION')))

app.synth()
