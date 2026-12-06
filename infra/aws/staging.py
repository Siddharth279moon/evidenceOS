"""Generate the single-region staging CloudFormation template without AWS access."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


def r(name: str) -> dict[str, str]:
    return {"Ref": name}


def a(name: str, field: str) -> dict[str, list[str]]:
    return {"Fn::GetAtt": [name, field]}


def s(value: str) -> dict[str, str]:
    return {"Fn::Sub": value}


def obj(kind: str, **properties: Any) -> dict[str, Any]:
    return {"Type": f"AWS::{kind}", "Properties": properties}


def app_env() -> list[dict[str, Any]]:
    values = {
        "EVIDENCEOS_ENVIRONMENT": "staging",
        "EVIDENCEOS_REGISTRATION_ENABLED": "false",
        "EVIDENCEOS_DB_HOST": a("Database", "Endpoint.Address"),
        "EVIDENCEOS_DB_USER": "evidenceos_app",
        "EVIDENCEOS_DB_NAME": "evidenceos",
        "EVIDENCEOS_REDIS_HOST": a("Cache", "PrimaryEndPoint.Address"),
        "EVIDENCEOS_OBJECT_STORAGE_USE_IAM": "true",
        "EVIDENCEOS_OBJECT_STORAGE_REGION": r("AWS::Region"),
        "EVIDENCEOS_OBJECT_STORAGE_BUCKET": r("BucketName"),
        "EVIDENCEOS_RERANKER_URL": "http://reranker.evidenceos.local:8081",
        "EVIDENCEOS_API_HOST": "0.0.0.0",
        "EVIDENCEOS_API_PORT": "8000",
    }
    return [{"Name": name, "Value": value} for name, value in values.items()]


def app_secrets() -> list[dict[str, Any]]:
    return [
        {"Name": "EVIDENCEOS_DB_PASSWORD", "ValueFrom": r("AppDbSecret")},
        {"Name": "EVIDENCEOS_REDIS_AUTH_TOKEN", "ValueFrom": r("RedisSecret")},
        {"Name": "EVIDENCEOS_AUTH_SIGNING_SECRET", "ValueFrom": r("AuthSecret")},
        {
            "Fn::If": [
                "HasProviderSecret",
                {"Name": "EVIDENCEOS_OPENAI_API_KEY", "ValueFrom": r("OpenAISecretArn")},
                r("AWS::NoValue"),
            ]
        },
    ]


def task(
    name: str, cpu: int, memory: int, command: list[str] | None = None, port: int | None = None
) -> dict[str, Any]:
    web = name == "web"
    migration = name == "migration"
    reranker = name == "reranker"
    container: dict[str, Any] = {
        "Name": name,
        "Image": r("WebImageUri" if web else "AppImageUri"),
        "Essential": True,
        "LogConfiguration": {
            "LogDriver": "awslogs",
            "Options": {
                "awslogs-group": r("LogGroup"),
                "awslogs-region": r("AWS::Region"),
                "awslogs-stream-prefix": name,
            },
        },
    }
    if command:
        container["Command"] = command
    if port:
        container["PortMappings"] = [{"ContainerPort": port, "Protocol": "tcp"}]
    if not web and not reranker:
        container["Environment"] = app_env()
        container["Secrets"] = app_secrets()
    if reranker:
        container["Environment"] = [
            {
                "Name": "EVIDENCEOS_RERANKER_MODEL_PATH",
                "Value": "/app/models/ms-marco-MiniLM-L6-v2-233902d",
            },
            {"Name": "HF_HUB_OFFLINE", "Value": "1"},
            {"Name": "TRANSFORMERS_OFFLINE", "Value": "1"},
        ]
    if name == "endpoint-evaluation":
        container["Environment"].append(
            {"Name": "EVIDENCEOS_STAGING_URL", "Value": s("https://${DomainName}")}
        )
    if migration:
        container["Command"] = ["python", "scripts/p14_migrate.py"]
        container["Secrets"] = app_secrets()[:3]
        container["Environment"].append(
            {"Name": "EVIDENCEOS_ADMIN_USER", "Value": "evidenceosadmin"}
        )
        container["Secrets"].append(
            {
                "Name": "EVIDENCEOS_ADMIN_PASSWORD",
                "ValueFrom": {
                    "Fn::Join": ["", [a("Database", "MasterUserSecret.SecretArn"), ":password::"]]
                },
            }
        )
    return obj(
        "ECS::TaskDefinition",
        Family=f"evidenceos-staging-{name}",
        RequiresCompatibilities=["FARGATE"],
        NetworkMode="awsvpc",
        Cpu=str(cpu),
        Memory=str(memory),
        ExecutionRoleArn=a("MigrationExecutionRole" if migration else "ExecutionRole", "Arn"),
        TaskRoleArn=a("MigrationRole" if migration else "WebRole" if web else "AppRole", "Arn"),
        ContainerDefinitions=[container],
        RuntimePlatform={"CpuArchitecture": "X86_64", "OperatingSystemFamily": "LINUX"},
    )


def service(name: str, target: str | None = None, port: int | None = None) -> dict[str, Any]:
    values: dict[str, Any] = {
        "ServiceName": f"evidenceos-staging-{name}",
        "Cluster": r("Cluster"),
        "TaskDefinition": r(name.capitalize() + "Task"),
        "DesiredCount": 1,
        "LaunchType": "FARGATE",
        "PlatformVersion": "1.4.0",
        "DeploymentConfiguration": {
            "MinimumHealthyPercent": 100,
            "MaximumPercent": 200,
            "DeploymentCircuitBreaker": {"Enable": True, "Rollback": True},
        },
        "NetworkConfiguration": {
            "AwsvpcConfiguration": {
                "AssignPublicIp": "DISABLED",
                "Subnets": [r("PrivateSubnetA"), r("PrivateSubnetB")],
                "SecurityGroups": [r("TaskSecurityGroup")],
            }
        },
    }
    if target:
        values["LoadBalancers"] = [
            {"ContainerName": name, "ContainerPort": port, "TargetGroupArn": r(target)}
        ]
    if name == "reranker":
        values["ServiceRegistries"] = [{"RegistryArn": a("RerankerDiscovery", "Arn")}]
    return obj("ECS::Service", **values)


def build() -> dict[str, Any]:
    p: dict[str, Any] = {
        "DomainName": {"Type": "String"},
        "HostedZoneId": {"Type": "AWS::Route53::HostedZone::Id"},
        "CertificateArn": {"Type": "String"},
        "BucketName": {"Type": "String", "AllowedPattern": "[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]"},
        "GitHubOwner": {"Type": "String"},
        "GitHubRepository": {"Type": "String"},
        "GitHubOidcProviderArn": {"Type": "String"},
        "BillingEmail": {"Type": "String", "Description": "Budget-alert recipient"},
        "OpenAISecretArn": {"Type": "String", "Default": ""},
        "AppImageUri": {"Type": "String", "Default": ""},
        "WebImageUri": {"Type": "String", "Default": ""},
        "DeployServices": {
            "Type": "String",
            "Default": "false",
            "AllowedValues": ["true", "false"],
        },
    }
    c = {
        "HasAppImage": {"Fn::Not": [{"Fn::Equals": [r("AppImageUri"), ""]}]},
        "DeployRuntime": {"Fn::Equals": [r("DeployServices"), "true"]},
        "HasProviderSecret": {"Fn::Not": [{"Fn::Equals": [r("OpenAISecretArn"), ""]}]},
    }
    x: dict[str, Any] = {}
    x["Vpc"] = obj(
        "EC2::VPC", CidrBlock="10.48.0.0/16", EnableDnsHostnames=True, EnableDnsSupport=True
    )
    x["InternetGateway"] = obj("EC2::InternetGateway")
    x["GatewayAttachment"] = obj(
        "EC2::VPCGatewayAttachment", VpcId=r("Vpc"), InternetGatewayId=r("InternetGateway")
    )
    for zone, az, public, private in (
        ("A", 0, "10.48.0.0/24", "10.48.10.0/24"),
        ("B", 1, "10.48.1.0/24", "10.48.11.0/24"),
    ):
        availability = {"Fn::Select": [az, {"Fn::GetAZs": ""}]}
        x[f"PublicSubnet{zone}"] = obj(
            "EC2::Subnet",
            VpcId=r("Vpc"),
            CidrBlock=public,
            MapPublicIpOnLaunch=True,
            AvailabilityZone=availability,
        )
        x[f"PrivateSubnet{zone}"] = obj(
            "EC2::Subnet",
            VpcId=r("Vpc"),
            CidrBlock=private,
            MapPublicIpOnLaunch=False,
            AvailabilityZone=availability,
        )
        for scope in ("Public", "Private"):
            x[f"{scope}RouteTable{zone}"] = obj("EC2::RouteTable", VpcId=r("Vpc"))
            x[f"{scope}Association{zone}"] = obj(
                "EC2::SubnetRouteTableAssociation",
                SubnetId=r(f"{scope}Subnet{zone}"),
                RouteTableId=r(f"{scope}RouteTable{zone}"),
            )
        x[f"PublicRoute{zone}"] = obj(
            "EC2::Route",
            RouteTableId=r(f"PublicRouteTable{zone}"),
            DestinationCidrBlock="0.0.0.0/0",
            GatewayId=r("InternetGateway"),
        )
        x[f"PrivateRoute{zone}"] = obj(
            "EC2::Route",
            RouteTableId=r(f"PrivateRouteTable{zone}"),
            DestinationCidrBlock="0.0.0.0/0",
            NatGatewayId=r("NatGateway"),
        )
    x["NatAddress"] = obj("EC2::EIP", Domain="vpc")
    x["NatGateway"] = obj(
        "EC2::NatGateway", AllocationId=a("NatAddress", "AllocationId"), SubnetId=r("PublicSubnetA")
    )
    x["NatGateway"]["DependsOn"] = "GatewayAttachment"
    x["AlbSecurityGroup"] = obj(
        "EC2::SecurityGroup",
        GroupDescription="Public HTTPS",
        VpcId=r("Vpc"),
        SecurityGroupIngress=[
            {"IpProtocol": "tcp", "FromPort": port, "ToPort": port, "CidrIp": "0.0.0.0/0"}
            for port in (80, 443)
        ],
    )
    x["TaskSecurityGroup"] = obj(
        "EC2::SecurityGroup", GroupDescription="Private application tasks", VpcId=r("Vpc")
    )
    for name, port, source in (
        ("Api", 8000, "AlbSecurityGroup"),
        ("Web", 8080, "AlbSecurityGroup"),
        ("Reranker", 8081, "TaskSecurityGroup"),
    ):
        x[f"{name}Ingress"] = obj(
            "EC2::SecurityGroupIngress",
            GroupId=r("TaskSecurityGroup"),
            IpProtocol="tcp",
            FromPort=port,
            ToPort=port,
            SourceSecurityGroupId=r(source),
        )
    for name, port in (("Db", 5432), ("Redis", 6379)):
        x[f"{name}SecurityGroup"] = obj(
            "EC2::SecurityGroup",
            GroupDescription=f"Private {name}",
            VpcId=r("Vpc"),
            SecurityGroupIngress=[
                {
                    "IpProtocol": "tcp",
                    "FromPort": port,
                    "ToPort": port,
                    "SourceSecurityGroupId": r("TaskSecurityGroup"),
                }
            ],
        )
    x["DbSubnets"] = obj(
        "RDS::DBSubnetGroup",
        DBSubnetGroupDescription="Private staging DB",
        SubnetIds=[r("PrivateSubnetA"), r("PrivateSubnetB")],
    )
    x["CacheSubnets"] = obj(
        "ElastiCache::SubnetGroup",
        Description="Private staging cache",
        SubnetIds=[r("PrivateSubnetA"), r("PrivateSubnetB")],
    )
    x["Database"] = obj(
        "RDS::DBInstance",
        Engine="postgres",
        EngineVersion="16.13",
        DBInstanceClass="db.t4g.small",
        AllocatedStorage="20",
        StorageType="gp3",
        DBName="evidenceos",
        MasterUsername="evidenceosadmin",
        ManageMasterUserPassword=True,
        DBSubnetGroupName=r("DbSubnets"),
        VPCSecurityGroups=[r("DbSecurityGroup")],
        PubliclyAccessible=False,
        MultiAZ=False,
        StorageEncrypted=True,
        BackupRetentionPeriod=1,
        DeletionProtection=False,
        AutoMinorVersionUpgrade=False,
    )
    x["Database"]["DeletionPolicy"] = "Delete"
    for name, length in (("AppDbSecret", 40), ("RedisSecret", 40), ("AuthSecret", 64)):
        x[name] = obj(
            "SecretsManager::Secret",
            GenerateSecretString={"PasswordLength": length, "ExcludePunctuation": True},
            Name=s(f"evidenceos/staging/${{AWS::StackName}}/{name}"),
        )
    x["Cache"] = obj(
        "ElastiCache::ReplicationGroup",
        ReplicationGroupDescription="Disposable staging Redis",
        Engine="redis",
        EngineVersion="7.1",
        CacheNodeType="cache.t4g.micro",
        NumCacheClusters=1,
        AutomaticFailoverEnabled=False,
        CacheSubnetGroupName=r("CacheSubnets"),
        SecurityGroupIds=[r("RedisSecurityGroup")],
        AtRestEncryptionEnabled=True,
        TransitEncryptionEnabled=True,
        AuthToken=s("{{resolve:secretsmanager:${RedisSecret}:SecretString}}"),
        SnapshotRetentionLimit=0,
    )
    x["Cache"]["DeletionPolicy"] = "Delete"
    x["Objects"] = obj(
        "S3::Bucket",
        BucketName=r("BucketName"),
        PublicAccessBlockConfiguration={
            "BlockPublicAcls": True,
            "IgnorePublicAcls": True,
            "BlockPublicPolicy": True,
            "RestrictPublicBuckets": True,
        },
        BucketEncryption={
            "ServerSideEncryptionConfiguration": [
                {"ServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}}
            ]
        },
        LifecycleConfiguration={
            "Rules": [
                {
                    "Id": "ExpireDisposableData",
                    "Status": "Enabled",
                    "ExpirationInDays": 14,
                    "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 7},
                }
            ]
        },
    )
    x["Objects"]["DeletionPolicy"] = "Delete"
    x["ObjectTlsPolicy"] = obj(
        "S3::BucketPolicy",
        Bucket=r("Objects"),
        PolicyDocument={
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Effect": "Deny",
                    "Principal": "*",
                    "Action": "s3:*",
                    "Resource": [a("Objects", "Arn"), s("${Objects.Arn}/*")],
                    "Condition": {"Bool": {"aws:SecureTransport": "false"}},
                }
            ],
        },
    )
    for name, suffix in (("AppRepository", "app"), ("WebRepository", "web")):
        x[name] = obj(
            "ECR::Repository",
            RepositoryName=f"evidenceos-staging-{suffix}",
            ImageTagMutability="IMMUTABLE",
            ImageScanningConfiguration={"ScanOnPush": True},
            EncryptionConfiguration={"EncryptionType": "AES256"},
            LifecyclePolicy={
                "LifecyclePolicyText": json.dumps(
                    {
                        "rules": [
                            {
                                "rulePriority": 1,
                                "description": "Keep ten",
                                "selection": {
                                    "tagStatus": "any",
                                    "countType": "imageCountMoreThan",
                                    "countNumber": 10,
                                },
                                "action": {"type": "expire"},
                            }
                        ]
                    }
                )
            },
        )
    x["Cluster"] = obj(
        "ECS::Cluster",
        ClusterName="evidenceos-staging",
        ClusterSettings=[{"Name": "containerInsights", "Value": "enabled"}],
    )
    x["LogGroup"] = obj(
        "Logs::LogGroup", LogGroupName=s("/evidenceos/staging/${AWS::StackName}"), RetentionInDays=7
    )
    x["Budget"] = obj(
        "Budgets::Budget",
        Budget={
            "BudgetName": s("evidenceos-staging-${AWS::StackName}"),
            "BudgetType": "COST",
            "TimeUnit": "MONTHLY",
            "BudgetLimit": {"Amount": 75, "Unit": "USD"},
        },
        NotificationsWithSubscribers=[
            {
                "Notification": {
                    "NotificationType": "ACTUAL",
                    "ComparisonOperator": "GREATER_THAN",
                    "Threshold": threshold,
                    "ThresholdType": "PERCENTAGE",
                },
                "Subscribers": [{"SubscriptionType": "EMAIL", "Address": r("BillingEmail")}],
            }
            for threshold in (50, 80, 100)
        ],
    )
    x["DiscoveryNamespace"] = obj(
        "ServiceDiscovery::PrivateDnsNamespace", Name="evidenceos.local", Vpc=r("Vpc")
    )
    x["RerankerDiscovery"] = obj(
        "ServiceDiscovery::Service",
        Name="reranker",
        NamespaceId=r("DiscoveryNamespace"),
        DnsConfig={"DnsRecords": [{"Type": "A", "TTL": 10}], "RoutingPolicy": "MULTIVALUE"},
        HealthCheckCustomConfig={"FailureThreshold": 1},
    )
    ecs_trust = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Principal": {"Service": "ecs-tasks.amazonaws.com"},
                "Action": "sts:AssumeRole",
            }
        ],
    }
    runtime_secrets = [
        r("AppDbSecret"),
        r("RedisSecret"),
        r("AuthSecret"),
        {"Fn::If": ["HasProviderSecret", r("OpenAISecretArn"), r("AWS::NoValue")]},
    ]
    pull_and_log = [
        {"Effect": "Allow", "Action": "ecr:GetAuthorizationToken", "Resource": "*"},
        {
            "Effect": "Allow",
            "Action": [
                "ecr:BatchCheckLayerAvailability",
                "ecr:GetDownloadUrlForLayer",
                "ecr:BatchGetImage",
            ],
            "Resource": [a("AppRepository", "Arn"), a("WebRepository", "Arn")],
        },
        {
            "Effect": "Allow",
            "Action": ["logs:CreateLogStream", "logs:PutLogEvents"],
            "Resource": a("LogGroup", "Arn"),
        },
    ]
    x["ExecutionRole"] = obj(
        "IAM::Role",
        AssumeRolePolicyDocument=ecs_trust,
        Policies=[
            {
                "PolicyName": "runtime-secrets",
                "PolicyDocument": {
                    "Version": "2012-10-17",
                    "Statement": [
                        *pull_and_log,
                        {
                            "Effect": "Allow",
                            "Action": "secretsmanager:GetSecretValue",
                            "Resource": runtime_secrets,
                        },
                    ],
                },
            }
        ],
    )
    x["MigrationExecutionRole"] = obj(
        "IAM::Role",
        AssumeRolePolicyDocument=ecs_trust,
        Policies=[
            {
                "PolicyName": "migration-secrets",
                "PolicyDocument": {
                    "Version": "2012-10-17",
                    "Statement": [
                        *pull_and_log,
                        {
                            "Effect": "Allow",
                            "Action": "secretsmanager:GetSecretValue",
                            "Resource": [
                                r("AppDbSecret"),
                                r("RedisSecret"),
                                r("AuthSecret"),
                                a("Database", "MasterUserSecret.SecretArn"),
                            ],
                        },
                    ],
                },
            }
        ],
    )
    x["AppRole"] = obj(
        "IAM::Role",
        AssumeRolePolicyDocument=ecs_trust,
        Policies=[
            {
                "PolicyName": "private-objects",
                "PolicyDocument": {
                    "Version": "2012-10-17",
                    "Statement": [
                        {
                            "Effect": "Allow",
                            "Action": "s3:ListBucket",
                            "Resource": a("Objects", "Arn"),
                        },
                        {
                            "Effect": "Allow",
                            "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"],
                            "Resource": s("${Objects.Arn}/*"),
                        },
                    ],
                },
            }
        ],
    )
    x["MigrationRole"] = obj("IAM::Role", AssumeRolePolicyDocument=ecs_trust)
    x["WebRole"] = obj("IAM::Role", AssumeRolePolicyDocument=ecs_trust)
    x["DeployRole"] = obj(
        "IAM::Role",
        AssumeRolePolicyDocument={
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Effect": "Allow",
                    "Principal": {"Federated": r("GitHubOidcProviderArn")},
                    "Action": "sts:AssumeRoleWithWebIdentity",
                    "Condition": {
                        "StringEquals": {
                            "token.actions.githubusercontent.com:aud": "sts.amazonaws.com",
                            "token.actions.githubusercontent.com:sub": s(
                                "repo:${GitHubOwner}/${GitHubRepository}:environment:staging"
                            ),
                        }
                    },
                }
            ],
        },
        Policies=[
            {
                "PolicyName": "staging-deploy",
                "PolicyDocument": {
                    "Version": "2012-10-17",
                    "Statement": [
                        {"Effect": "Allow", "Action": "ecr:GetAuthorizationToken", "Resource": "*"},
                        {
                            "Effect": "Allow",
                            "Action": [
                                "ecr:BatchCheckLayerAvailability",
                                "ecr:InitiateLayerUpload",
                                "ecr:UploadLayerPart",
                                "ecr:CompleteLayerUpload",
                                "ecr:PutImage",
                                "ecr:DescribeImages",
                            ],
                            "Resource": [a("AppRepository", "Arn"), a("WebRepository", "Arn")],
                        },
                        {
                            "Effect": "Allow",
                            "Action": ["ecs:DescribeTaskDefinition", "ecs:RegisterTaskDefinition"],
                            "Resource": s(
                                "arn:${AWS::Partition}:ecs:${AWS::Region}:${AWS::AccountId}:task-definition/evidenceos-staging-*"
                            ),
                        },
                        {
                            "Effect": "Allow",
                            "Action": "ecs:RunTask",
                            "Resource": s(
                                "arn:${AWS::Partition}:ecs:${AWS::Region}:${AWS::AccountId}:task-definition/evidenceos-staging-*"
                            ),
                            "Condition": {"ArnEquals": {"ecs:cluster": a("Cluster", "Arn")}},
                        },
                        {
                            "Effect": "Allow",
                            "Action": ["ecs:DescribeServices", "ecs:UpdateService"],
                            "Resource": s(
                                "arn:${AWS::Partition}:ecs:${AWS::Region}:${AWS::AccountId}:service/evidenceos-staging/evidenceos-staging-*"
                            ),
                        },
                        {
                            "Effect": "Allow",
                            "Action": ["ecs:ListTasks", "ecs:DescribeTasks"],
                            "Resource": "*",
                            "Condition": {"ArnEquals": {"ecs:cluster": a("Cluster", "Arn")}},
                        },
                        {
                            "Effect": "Allow",
                            "Action": "cloudformation:DescribeStacks",
                            "Resource": s(
                                "arn:${AWS::Partition}:cloudformation:${AWS::Region}:${AWS::AccountId}:stack/${AWS::StackName}/*"
                            ),
                        },
                        {
                            "Effect": "Allow",
                            "Action": "iam:PassRole",
                            "Resource": [
                                a("ExecutionRole", "Arn"),
                                a("MigrationExecutionRole", "Arn"),
                                a("AppRole", "Arn"),
                                a("MigrationRole", "Arn"),
                                a("WebRole", "Arn"),
                            ],
                            "Condition": {
                                "StringEquals": {"iam:PassedToService": "ecs-tasks.amazonaws.com"}
                            },
                        },
                    ],
                },
            }
        ],
    )
    x["LoadBalancer"] = obj(
        "ElasticLoadBalancingV2::LoadBalancer",
        Scheme="internet-facing",
        Type="application",
        Subnets=[r("PublicSubnetA"), r("PublicSubnetB")],
        SecurityGroups=[r("AlbSecurityGroup")],
    )
    for name, port, path in (
        ("ApiTarget", 8000, "/health/ready"),
        ("WebTarget", 8080, "/health/live"),
    ):
        x[name] = obj(
            "ElasticLoadBalancingV2::TargetGroup",
            VpcId=r("Vpc"),
            Protocol="HTTP",
            Port=port,
            TargetType="ip",
            HealthCheckPath=path,
            HealthCheckProtocol="HTTP",
            Matcher={"HttpCode": "200"},
        )
    x["HttpsListener"] = obj(
        "ElasticLoadBalancingV2::Listener",
        LoadBalancerArn=r("LoadBalancer"),
        Port=443,
        Protocol="HTTPS",
        Certificates=[{"CertificateArn": r("CertificateArn")}],
        SslPolicy="ELBSecurityPolicy-TLS13-1-2-2021-06",
        DefaultActions=[{"Type": "forward", "TargetGroupArn": r("WebTarget")}],
    )
    x["HttpRedirect"] = obj(
        "ElasticLoadBalancingV2::Listener",
        LoadBalancerArn=r("LoadBalancer"),
        Port=80,
        Protocol="HTTP",
        DefaultActions=[
            {
                "Type": "redirect",
                "RedirectConfig": {"Protocol": "HTTPS", "Port": "443", "StatusCode": "HTTP_301"},
            }
        ],
    )
    for n, paths in enumerate(
        (
            ("/health/*", "/auth*", "/organizations*", "/projects*", "/documents*"),
            (
                "/document-versions*",
                "/ingestion-jobs*",
                "/conversations*",
                "/answers*",
                "/citations*",
            ),
            ("/requirements*",),
        ),
        1,
    ):
        x[f"ApiRule{n}"] = obj(
            "ElasticLoadBalancingV2::ListenerRule",
            ListenerArn=r("HttpsListener"),
            Priority=n,
            Conditions=[{"Field": "path-pattern", "PathPatternConfig": {"Values": list(paths)}}],
            Actions=[{"Type": "forward", "TargetGroupArn": r("ApiTarget")}],
        )
    x["DnsRecord"] = obj(
        "Route53::RecordSet",
        HostedZoneId=r("HostedZoneId"),
        Name=r("DomainName"),
        Type="A",
        AliasTarget={
            "DNSName": a("LoadBalancer", "DNSName"),
            "HostedZoneId": a("LoadBalancer", "CanonicalHostedZoneID"),
        },
    )
    x["MigrationTask"] = task("migration", 512, 1024)
    x["MigrationTask"]["Condition"] = "HasAppImage"
    x["ProviderSmokeTask"] = task(
        "provider-smoke", 512, 1024, ["python", "scripts/p14_provider_smoke.py"]
    )
    x["ProviderSmokeTask"]["Condition"] = "HasAppImage"
    x["EvaluationTask"] = task(
        "evaluation",
        512,
        1024,
        [
            "python",
            "scripts/p10_evaluate.py",
            "--split",
            "full",
            "--gate",
            "--output",
            "/tmp/p10-stage",
        ],
    )
    x["EvaluationTask"]["Condition"] = "HasAppImage"
    x["EndpointEvaluationTask"] = task(
        "endpoint-evaluation",
        512,
        1024,
        ["python", "scripts/p14_endpoint_evaluate.py"],
    )
    x["EndpointEvaluationTask"]["Condition"] = "HasAppImage"
    for name, cpu, memory, command, port, target in (
        ("api", 2048, 4096, None, 8000, "ApiTarget"),
        (
            "worker",
            2048,
            4096,
            [
                "celery",
                "-A",
                "evidenceos.worker:celery_app",
                "worker",
                "--loglevel=INFO",
                "--concurrency=1",
            ],
            None,
            None,
        ),
        ("dispatcher", 512, 1024, ["python", "-m", "evidenceos.intake.dispatcher"], None, None),
        (
            "reranker",
            2048,
            4096,
            [
                "uvicorn",
                "evidenceos.reranking.api:app",
                "--host",
                "0.0.0.0",
                "--port",
                "8081",
                "--workers",
                "1",
            ],
            8081,
            None,
        ),
        ("web", 256, 512, None, 8080, "WebTarget"),
    ):
        logical = name.capitalize()
        x[f"{logical}Task"] = task(name, cpu, memory, command, port)
        x[f"{logical}Task"]["Condition"] = "DeployRuntime"
        x[f"{logical}Service"] = service(name, target, port)
        x[f"{logical}Service"]["Condition"] = "DeployRuntime"
    return {
        "AWSTemplateFormatVersion": "2010-09-09",
        "Description": "Disposable Frankfurt EvidenceOS staging",
        "Parameters": p,
        "Conditions": c,
        "Resources": x,
        "Outputs": {
            "HttpsUrl": {"Value": s("https://${DomainName}")},
            "Cluster": {"Value": r("Cluster")},
            "PrivateSubnetA": {"Value": r("PrivateSubnetA")},
            "PrivateSubnetB": {"Value": r("PrivateSubnetB")},
            "TaskSecurityGroup": {"Value": r("TaskSecurityGroup")},
            "AppRepositoryUri": {"Value": a("AppRepository", "RepositoryUri")},
            "WebRepositoryUri": {"Value": a("WebRepository", "RepositoryUri")},
            "DeployRoleArn": {"Value": a("DeployRole", "Arn")},
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    # Keep below CloudFormation's 51,200-byte inline TemplateBody limit.
    content = json.dumps(build(), separators=(",", ":"), sort_keys=True) + "\n"
    if args.output:
        args.output.write_text(content, encoding="utf-8")
    else:
        print(content, end="")


if __name__ == "__main__":
    main()
