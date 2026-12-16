# Everyday commands. `make` lists them.
SHELL := /bin/bash
.DEFAULT_GOAL := help

AWS_PROFILE ?= metalforge
REGION      ?= ap-south-1
CLUSTER     ?= metalforge-eks-main

VENV    := .venv/bin
TF      = terraform -chdir=infra/terraform/$(1)
AWS     := aws --profile $(AWS_PROFILE) --region $(REGION)
# Always name the cluster, so a command can never reach whatever kubectl pointed at last.
KUBECTL := kubectl --context $(CLUSTER)

.PHONY: help setup test scale-test slo-rules game-day lint run up deploy ui down servers-gone

help: ## List the commands
	@grep -hE '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | sed 's/:.*## /\t/' | expand -t 14

setup: ## Create the virtualenv and install everything
	python3 -m venv .venv
	$(VENV)/pip install -r requirements-dev.txt

test: ## Run the tests (needs Docker)
	$(VENV)/pytest

scale-test: ## Measure the operator against 50 to 1000 fake servers (needs Docker, ~25 min)
	$(VENV)/python scale/run.py --servers 50 250 500 1000

slo-rules: ## Regenerate the alert rules from k8s/slo/slos.yaml (needs Docker)
	docker run --rm -v "$(CURDIR)/k8s/slo:/slo:ro" ghcr.io/slok/sloth:v0.16.0 generate -i /slo/slos.yaml \
	  > k8s/slo/rules.yaml

game-day: ## Break the running AWS stack on purpose and time the alerts (about 45 min)
	AWS_PROFILE=$(AWS_PROFILE) $(VENV)/python -m gameday.run --profile $(AWS_PROFILE)

lint: ## Check Python and Terraform style
	$(VENV)/ruff check .
	$(VENV)/ruff format --check .
	$(VENV)/ansible-lint ansible/
	terraform fmt -check -recursive infra/terraform

run: ## Run the API locally, in memory, without authentication
	METALFORGE_AUTH_DISABLED=true $(VENV)/uvicorn app.main:app --port 8000

up: ## Build the stack on AWS (billed by the hour; each plan waits for "yes")
	@set -e; for layer in network eks data fleet; do \
	  $(call TF,$$layer) init -input=false; \
	  $(call TF,$$layer) apply; \
	done
	$(AWS) eks update-kubeconfig --name $(CLUSTER) --alias $(CLUSTER)
	helm repo add eks https://aws.github.io/eks-charts --force-update
	helm upgrade --install aws-load-balancer-controller eks/aws-load-balancer-controller --version 3.7.1 \
	  --kube-context $(CLUSTER) -n kube-system --wait \
	  --set clusterName=$(CLUSTER) --set region=$(REGION) \
	  --set vpcId=$$($(call TF,eks) output -raw vpc_id) \
	  --set serviceAccount.name=aws-load-balancer-controller
	$(call TF,platform) init -input=false
	$(call TF,platform) apply
	$(MAKE) deploy

deploy: ## Hand the cluster to Argo CD (part of `up`)
	@set -e; for app in kyverno policies inventory-api operator servers monitoring; do \
	  $(KUBECTL) apply -f k8s/argocd/$$app.yaml; \
	done
	TARGET_GROUP_ARN=$$($(call TF,fleet) output -raw target_group_arn) \
	  envsubst < k8s/inventory-api/targetgroupbinding.yaml | $(KUBECTL) apply -f -
	ALLOWED_CIDR="$$(curl -fsS https://checkip.amazonaws.com)/32" \
	  envsubst < k8s/inventory-api/ingress.yaml | $(KUBECTL) apply -f -

ui: ## Open Grafana, Prometheus and Alertmanager on localhost (Ctrl-C stops)
	@echo "Grafana       http://localhost:3000  (user admin; logs are under Explore, Loki)"
	@echo "Prometheus    http://localhost:9090"
	@echo "Alertmanager  http://localhost:9093"
	@echo "Password:     $$($(KUBECTL) -n monitoring get secret grafana-admin -o jsonpath='{.data.admin-password}' | base64 -d)"
	@trap 'kill 0' INT TERM; \
	  $(KUBECTL) -n monitoring port-forward svc/grafana 3000:80 >/dev/null & \
	  $(KUBECTL) -n monitoring port-forward svc/monitoring-prometheus 9090:9090 >/dev/null & \
	  $(KUBECTL) -n monitoring port-forward svc/monitoring-alertmanager 9093:9093 >/dev/null & \
	  wait

# Only the operator removes its instances, so this happens while the cluster and the API still run.
down: ## Delete the servers, then destroy the stack (each plan waits for "yes")
	@set -e; if $(KUBECTL) get crd servers.metalforge.dev >/dev/null 2>&1; then \
	  $(KUBECTL) -n argocd delete application servers --ignore-not-found; \
	  $(KUBECTL) -n fleet delete servers --all --timeout=5m; \
	fi
	$(MAKE) servers-gone
	@set -e; if $(KUBECTL) get crd applications.argoproj.io >/dev/null 2>&1; then \
	  $(KUBECTL) -n argocd delete application operator inventory-api policies kyverno \
	    monitoring-rules blackbox-exporter alloy loki kube-prometheus-stack --ignore-not-found; \
	  $(KUBECTL) -n inventory delete ingress/inventory-api targetgroupbinding/inventory-api-internal \
	    --ignore-not-found --timeout=3m; \
	fi
	@set -e; for layer in platform fleet data eks network; do \
	  $(call TF,$$layer) init -input=false; \
	  $(call TF,$$layer) destroy; \
	done

servers-gone: ## Fail if any server instance still exists
	@left=$$($(AWS) ec2 describe-instances \
	  --filters Name=tag-key,Values=metalforge-server-uid \
	            Name=instance-state-name,Values=pending,running,stopping,stopped \
	  --query 'Reservations[].Instances[].InstanceId' --output text) || exit 1; \
	if [ -n "$$left" ]; then echo "Server instances still exist: $$left. Stopping here."; exit 1; fi
