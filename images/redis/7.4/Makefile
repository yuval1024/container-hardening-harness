# SafeContainers - Redis 7.4
# Self-contained build targets; shared tests live at ../tests/ and ../upstream-tests/

IMAGE_NAME ?= redis
REGISTRY ?= localhost/safecontainers
export REGISTRY
VERSION ?= 7.4.8
TAG = $(REGISTRY)/$(IMAGE_NAME):$(VERSION)-hardened
VANILLA_TAG = $(REGISTRY)/$(IMAGE_NAME):$(VERSION)-vanilla

.PHONY: build build-vanilla test test-vanilla upstream-test upstream-test-quick benchmark benchmark-vanilla scan scan-vanilla compare clean help

help:
	@echo "Redis 7.4 Hardened Image"
	@echo ""
	@echo "  make build              Build hardened image (VERSION=$(VERSION))"
	@echo "  make build-vanilla      Build vanilla baseline image"
	@echo "  make test               Run pytest functional tests (hardened)"
	@echo "  make test-vanilla       Run pytest functional tests (vanilla)"
	@echo "  make upstream-test      Run official Redis TCL test suite"
	@echo "  make upstream-test-quick  Run a few core upstream tests"
	@echo "  make benchmark          Run memtier_benchmark (hardened)"
	@echo "  make benchmark-vanilla  Run memtier_benchmark (vanilla)"
	@echo "  make scan               Run Trivy CVE scan (hardened)"
	@echo "  make scan-vanilla       Run Trivy CVE scan (vanilla)"
	@echo "  make compare            Build both + scan both for CVE comparison"
	@echo "  make clean              Remove built images"
	@echo ""
	@echo "Options:"
	@echo "  VERSION=7.4.8           Set version (default: 7.4.8)"
	@echo "  REGISTRY=localhost/safecontainers/dev  Tag prefix (default: localhost/safecontainers; keep that prefix)"

build:
	docker build --build-arg VERSION=$(VERSION) -t $(TAG) image/

build-vanilla:
	docker build --build-arg VERSION=$(VERSION) -t $(VANILLA_TAG) -f image/Dockerfile.vanilla image/

test:
	cd ../tests && python3 -m pytest test_redis_deep.py -v -o "addopts=" --image $(TAG)

test-vanilla: build-vanilla
	cd ../tests && python3 -m pytest test_redis_deep.py -v -o "addopts=" --image $(VANILLA_TAG)

upstream-test:
	cd ../upstream-tests && ./run.sh $(TAG)

upstream-test-quick:
	cd ../upstream-tests && ./run.sh $(TAG) --quick

benchmark:
	cd ../benchmarks && ./run.sh $(TAG)

benchmark-vanilla: build-vanilla
	cd ../benchmarks && ./run.sh $(VANILLA_TAG)

scan:
	trivy image --severity HIGH,CRITICAL $(TAG)

scan-vanilla: build-vanilla
	trivy image --severity HIGH,CRITICAL $(VANILLA_TAG)

compare: build build-vanilla
	@echo "=== CVE Scan: Hardened ==="
	@trivy image --severity HIGH,CRITICAL --quiet $(TAG)
	@echo ""
	@echo "=== CVE Scan: Vanilla ==="
	@trivy image --severity HIGH,CRITICAL --quiet $(VANILLA_TAG)
	@echo ""
	@echo "=== Image Size Comparison ==="
	@docker images --format "{{.Repository}}:{{.Tag}}  {{.Size}}" $(TAG)
	@docker images --format "{{.Repository}}:{{.Tag}}  {{.Size}}" $(VANILLA_TAG)

# -f: an image that does not exist is not an error; any other failure is.
clean:
	docker rmi -f $(TAG) $(VANILLA_TAG)
