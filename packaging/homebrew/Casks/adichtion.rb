cask "adichtion" do
  version "1.2.0"
  sha256 "c6c0b8359c252235b36f7a545c708596c8b3a648820414b50743838efd2f8367"

  url "https://github.com/emilwalsted/adichtion/releases/download/v#{version}/adichtion-#{version}.dmg"
  name "adichtion"
  desc "Viewer and exporter for LabChart .adicht recordings"
  homepage "https://www.respmech.dk/adichtion.html"

  livecheck do
    url :url
    strategy :github_latest
  end

  # The dmg is built on Apple silicon only (briefcase, universal_build = false).
  depends_on arch: :arm64
  depends_on macos: ">= :monterey"

  app "adichtion.app"

  zap trash: [
    "~/Library/Preferences/com.adichtion.adichtion.plist",
    "~/Library/Saved Application State/dk.emilwalsted.adichtion.savedState",
  ]
end
