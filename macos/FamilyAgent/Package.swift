// swift-tools-version:5.10
// Native macOS front end for the Family Agent engine.
//   swift build -c release && ./build-app.sh   (or open Package.swift in Xcode)
import PackageDescription

let package = Package(
    name: "FamilyAgent",
    platforms: [.macOS(.v14)],
    products: [
        .executable(name: "FamilyAgent", targets: ["FamilyAgent"]),
        .library(name: "FamilyAgentKit", targets: ["FamilyAgentKit"]),
    ],
    targets: [
        // Foundation-only: models, API client, cadence logic. Builds and tests on Linux too.
        .target(name: "FamilyAgentKit"),
        // SwiftUI app (menu bar + main window).
        .executableTarget(name: "FamilyAgent", dependencies: ["FamilyAgentKit"]),
        .testTarget(
            name: "FamilyAgentKitTests",
            dependencies: ["FamilyAgentKit"],
            resources: [.copy("Fixtures")]
        ),
    ]
)
