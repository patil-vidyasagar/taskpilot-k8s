Vagrant.configure("2") do |config|
  config.vm.box         = "generic/rocky9"
  config.vm.box_version = "~> 4.3"
  config.vm.hostname    = "rocky-lab-03"

  # Port Forwards
  config.vm.network "forwarded_port", guest: 80,   host: 80,   id: "http"
  config.vm.network "forwarded_port", guest: 443,  host: 443,  id: "https"
  config.vm.network "forwarded_port", guest: 8080, host: 8080, id: "argocd"
  config.vm.network "forwarded_port", guest: 3000, host: 3000, id: "grafana"

  config.vm.provider "virtualbox" do |vb|
    vb.name   = "rocky-lab-03"
    vb.memory = 5120
    vb.cpus   = 4
  end

  config.vm.synced_folder ".", "/vagrant", disabled: true

  # AUTOMATED PROVISIONING
  config.vm.provision "shell", inline: <<-SHELL
    echo "=== Installing Docker ==="
    dnf install -y dnf-plugins-core
    dnf config-manager --add-repo https://download.docker.com/linux/rhel/docker-ce.repo
    dnf install -y docker-ce docker-ce-cli containerd.io
    systemctl enable --now docker
    usermod -aG docker vagrant

    echo "=== Installing Ansible ==="
    dnf install -y ansible-core git

    echo "=== Installing Kubectl ==="
    curl -LO "https://dl.k8s.io/release/$(curl -sL https://dl.k8s.io/release/stable.txt)/bin/linux/amd64/kubectl"
    install -m 0755 kubectl /usr/local/bin/kubectl

    echo "=== Installing Kind ==="
    curl -Lo ./kind https://kind.sigs.k8s.io/dl/v0.24.0/kind-linux-amd64
    chmod +x ./kind
    mv ./kind /usr/local/bin/kind

    echo "=== Installing Helm ==="
    curl -fsSL -o get_helm.sh https://raw.githubusercontent.com/helm/helm/main/scripts/get-helm-3
    chmod 700 get_helm.sh
    ./get_helm.sh
    rm get_helm.sh

    echo "=== Open Firewall Ports ==="
    firewall-cmd --permanent --add-port=80/tcp
    firewall-cmd --permanent --add-port=443/tcp
    firewall-cmd --permanent --add-port=3000/tcp
    firewall-cmd --permanent --add-port=8080/tcp
    firewall-cmd --reload
  SHELL
end
