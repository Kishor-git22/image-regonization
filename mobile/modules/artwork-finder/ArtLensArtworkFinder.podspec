require "json"

package = JSON.parse(File.read(File.join(__dir__, "package.json")))

Pod::Spec.new do |s|
  s.name         = "ArtLensArtworkFinder"
  s.version      = package["version"]
  s.summary      = package["description"]
  s.homepage     = package["homepage"]
  s.license      = package["license"]
  s.authors      = package["author"]

  # The oldest iOS the app itself runs on.
  s.platforms    = { :ios => "16.4" }
  s.source       = { :git => "https://github.com/Kishor-git22/image-regonization.git", :tag => "#{s.version}" }
  s.pod_target_xcconfig = { 'DEFINES_MODULE' => 'YES' }

  s.source_files = [
    "ios/**/*.{swift}",
    "ios/**/*.{m,mm}",
  ]
  # Apple's own frameworks, part of iOS: nothing is downloaded.
  s.frameworks = "CoreML", "Accelerate", "ImageIO"

  load 'nitrogen/generated/ios/ArtLensArtworkFinder+autolinking.rb'
  add_nitrogen_files(s)

  s.dependency 'React-jsi'
  s.dependency 'React-callinvoker'
  install_modules_dependencies(s)
end
