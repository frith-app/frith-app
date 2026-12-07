fn main() {
    // setup.rs bakes in the release tag the bootstrap installs (option_env!)
    println!("cargo:rerun-if-env-changed=SHIEL_RELEASE_REF");
    tauri_build::build()
}
