import React, { useEffect, useRef, useState } from 'react';
import { Canvas, useFrame } from '@react-three/fiber';
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader';
import { VRMLoaderPlugin, VRMUtils } from '@pixiv/three-vrm';
import * as THREE from 'three';

/* ============================
   Smooth interpolation helper
   ============================ */
function lerp(current, target, speed, delta) {
    return current + (target - current) * Math.min(speed * delta, 1);
}

/* ============================
   Animation Definitions
   Each animation is a function(progress) => pose
   progress goes from 0.0 to 1.0
   Returns an object with bone targets and expression targets
   ============================ */

// Helper: easeInOut for smoother curves
function easeInOutSine(t) {
    return -(Math.cos(Math.PI * t) - 1) / 2;
}
function easeOutBack(t) {
    const c1 = 1.70158;
    const c3 = c1 + 1;
    return 1 + c3 * Math.pow(t - 1, 3) + c1 * Math.pow(t - 1, 2);
}
function easeOutElastic(t) {
    if (t === 0 || t === 1) return t;
    return Math.pow(2, -10 * t) * Math.sin((t * 10 - 0.75) * (2 * Math.PI / 3)) + 1;
}

const ANIMATIONS = [
    // ---- 0: Excited Wave (挥手打招呼) ----
    {
        name: 'wave',
        duration: 1.6,
        getPose(p) {
            const pose = { expr: {} };
            if (p < 0.2) {
                // Raise right arm
                const t = easeInOutSine(p / 0.2);
                pose.rightUpperArm_z = -1.25 + t * (-2.8 - (-1.25));
                pose.rightLowerArm_z = t * 0.6;
                pose.spine_x = 0;
                pose.expr.happy = t * 0.8;
            } else if (p < 0.8) {
                // Wave back and forth (3 waves)
                const waveP = (p - 0.2) / 0.6;
                const wave = Math.sin(waveP * Math.PI * 6) * 0.4;
                pose.rightUpperArm_z = -2.8;
                pose.rightLowerArm_z = 0.6 + wave;
                pose.rightHand_z = wave * 0.5;
                pose.spine_x = Math.sin(waveP * Math.PI * 3) * 0.04;
                pose.head_z = Math.sin(waveP * Math.PI * 3) * 0.08;
                pose.expr.happy = 0.8 + Math.sin(waveP * Math.PI * 2) * 0.2;
            } else {
                // Return to idle
                const t = easeInOutSine((p - 0.8) / 0.2);
                pose.rightUpperArm_z = -2.8 + t * (-1.25 - (-2.8));
                pose.rightLowerArm_z = (1 - t) * 0.6;
                pose.spine_x = 0;
                pose.expr.happy = (1 - t) * 0.8;
            }
            return pose;
        }
    },

    // ---- 1: Happy Jump Cheer (开心跳跃欢呼) ----
    {
        name: 'cheer',
        duration: 1.2,
        getPose(p) {
            const pose = { expr: {} };
            if (p < 0.15) {
                // Squat anticipation
                const t = easeInOutSine(p / 0.15);
                pose.height = -t * 0.15;
                pose.spine_x = t * 0.15;
                pose.leftUpperArm_z = 1.25 + t * 0.3;
                pose.rightUpperArm_z = -1.25 - t * 0.3;
                pose.leftUpperLeg_x = -t * 0.3;
                pose.rightUpperLeg_x = -t * 0.3;
                pose.leftLowerLeg_x = t * 0.4;
                pose.rightLowerLeg_x = t * 0.4;
            } else if (p < 0.55) {
                // Jump up + arms up
                const t = easeOutBack((p - 0.15) / 0.4);
                const airT = Math.sin(((p - 0.15) / 0.4) * Math.PI);
                pose.height = airT * 0.4;
                pose.spine_x = -t * 0.08;
                pose.leftUpperArm_z = 1.25 - t * 2.5;
                pose.rightUpperArm_z = -1.25 + t * 2.5;
                pose.leftLowerArm_z = -t * 0.3;
                pose.rightLowerArm_z = t * 0.3;
                pose.leftUpperLeg_x = 0;
                pose.rightUpperLeg_x = 0;
                pose.leftLowerLeg_x = airT * 0.2;
                pose.rightLowerLeg_x = airT * 0.2;
                pose.expr.happy = t;
                pose.expr.surprised = (1 - t) * 0.5;
            } else if (p < 0.75) {
                // Land with bounce
                const t = easeOutElastic((p - 0.55) / 0.2);
                pose.height = (1 - t) * 0.1;
                pose.spine_x = (1 - t) * 0.1;
                pose.leftUpperArm_z = 1.25 - 2.5 + t * 1.0;
                pose.rightUpperArm_z = -1.25 + 2.5 - t * 1.0;
                pose.leftLowerArm_z = -0.3 + t * 0.3;
                pose.rightLowerArm_z = 0.3 - t * 0.3;
                pose.leftLowerLeg_x = (1 - t) * 0.3;
                pose.rightLowerLeg_x = (1 - t) * 0.3;
                pose.expr.happy = 1.0;
            } else {
                // Return to idle
                const t = easeInOutSine((p - 0.75) / 0.25);
                pose.leftUpperArm_z = 1.25 - 1.5 + t * 1.5;
                pose.rightUpperArm_z = -1.25 + 1.5 - t * 1.5;
                pose.expr.happy = 1 - t;
            }
            return pose;
        }
    },

    // ---- 2: Cute Bow (可爱鞠躬) ----
    {
        name: 'bow',
        duration: 1.4,
        getPose(p) {
            const pose = { expr: {} };
            if (p < 0.3) {
                // Bow down
                const t = easeInOutSine(p / 0.3);
                pose.spine_x = t * 0.45;
                pose.head_x = t * 0.2;
                pose.leftUpperArm_z = 1.25 + t * 0.4;
                pose.rightUpperArm_z = -1.25 - t * 0.4;
                pose.leftLowerArm_z = -t * 0.5;
                pose.rightLowerArm_z = t * 0.5;
                pose.expr.happy = t * 0.5;
            } else if (p < 0.6) {
                // Hold bow, small nod
                const hold = (p - 0.3) / 0.3;
                const nod = Math.sin(hold * Math.PI * 2) * 0.06;
                pose.spine_x = 0.45 + nod;
                pose.head_x = 0.2 + nod * 0.5;
                pose.leftUpperArm_z = 1.65;
                pose.rightUpperArm_z = -1.65;
                pose.leftLowerArm_z = -0.5;
                pose.rightLowerArm_z = 0.5;
                pose.expr.happy = 0.5 + Math.sin(hold * Math.PI) * 0.3;
            } else {
                // Rise back
                const t = easeInOutSine((p - 0.6) / 0.4);
                pose.spine_x = 0.45 * (1 - t);
                pose.head_x = 0.2 * (1 - t);
                pose.leftUpperArm_z = 1.65 - t * 0.4;
                pose.rightUpperArm_z = -1.65 + t * 0.4;
                pose.leftLowerArm_z = -0.5 * (1 - t);
                pose.rightLowerArm_z = 0.5 * (1 - t);
                pose.expr.happy = 0.8 * (1 - t);
            }
            return pose;
        }
    },

    // ---- 3: Happy Spin (开心转圈) ----
    {
        name: 'spin',
        duration: 1.5,
        getPose(p) {
            const pose = { expr: {} };
            if (p < 0.1) {
                const t = easeInOutSine(p / 0.1);
                pose.leftUpperArm_z = 1.25 - t * 1.5;
                pose.rightUpperArm_z = -1.25 + t * 1.5;
                pose.expr.happy = t * 0.6;
            } else if (p < 0.8) {
                const spinP = (p - 0.1) / 0.7;
                // Full 360 spin
                pose.sceneRotY = spinP * Math.PI * 2;
                pose.leftUpperArm_z = 1.25 - 1.5;
                pose.rightUpperArm_z = -1.25 + 1.5;
                pose.height = Math.sin(spinP * Math.PI) * 0.15;
                // Skirt/hair-like body sway
                pose.spine_z = Math.sin(spinP * Math.PI * 4) * 0.05;
                pose.expr.happy = 0.6 + Math.sin(spinP * Math.PI) * 0.4;
            } else {
                const t = easeInOutSine((p - 0.8) / 0.2);
                pose.leftUpperArm_z = (1.25 - 1.5) + t * 1.5;
                pose.rightUpperArm_z = (-1.25 + 1.5) - t * 1.5;
                pose.sceneRotY = 0;
                pose.expr.happy = 1.0 * (1 - t);
            }
            return pose;
        }
    },

    // ---- 4: Shy Fidget (害羞扭捏) ----
    {
        name: 'shy',
        duration: 1.8,
        getPose(p) {
            const pose = { expr: {} };
            if (p < 0.2) {
                const t = easeInOutSine(p / 0.2);
                // Bring hands together in front
                pose.leftUpperArm_z = 1.25 - t * 1.8;
                pose.rightUpperArm_z = -1.25 + t * 1.8;
                pose.leftLowerArm_z = -t * 1.2;
                pose.rightLowerArm_z = t * 1.2;
                pose.head_x = t * 0.15;
                pose.head_z = t * 0.1;
                pose.spine_x = t * 0.08;
            } else if (p < 0.75) {
                const fidget = (p - 0.2) / 0.55;
                // Fidget side to side
                const sway = Math.sin(fidget * Math.PI * 5) * 0.06;
                pose.leftUpperArm_z = 1.25 - 1.8;
                pose.rightUpperArm_z = -1.25 + 1.8;
                pose.leftLowerArm_z = -1.2 + Math.sin(fidget * Math.PI * 4) * 0.15;
                pose.rightLowerArm_z = 1.2 - Math.sin(fidget * Math.PI * 4) * 0.15;
                pose.head_x = 0.15;
                pose.head_z = 0.1 + sway;
                pose.spine_z = sway * 0.5;
                pose.spine_x = 0.08;
                // Blush expression
                pose.expr.relaxed = 0.6 + Math.sin(fidget * Math.PI * 2) * 0.2;
                // Alternate expressions
                if (Math.sin(fidget * Math.PI * 3) > 0.5) {
                    pose.expr.happy = 0.4;
                }
            } else {
                const t = easeInOutSine((p - 0.75) / 0.25);
                pose.leftUpperArm_z = (1.25 - 1.8) + t * 1.8;
                pose.rightUpperArm_z = (-1.25 + 1.8) - t * 1.8;
                pose.leftLowerArm_z = -1.2 * (1 - t);
                pose.rightLowerArm_z = 1.2 * (1 - t);
                pose.head_x = 0.15 * (1 - t);
                pose.head_z = 0.1 * (1 - t);
                pose.spine_x = 0.08 * (1 - t);
                pose.expr.relaxed = 0.6 * (1 - t);
            }
            return pose;
        }
    },

    // ---- 5: Mini Dance (小小的舞蹈) ----
    {
        name: 'dance',
        duration: 2.0,
        getPose(p) {
            const pose = { expr: {} };

            if (p < 0.1) {
                const t = easeInOutSine(p / 0.1);
                pose.expr.happy = t * 0.8;
            } else if (p < 0.85) {
                const dp = (p - 0.1) / 0.75;
                // Side-to-side body sway
                const sway = Math.sin(dp * Math.PI * 6);
                pose.spine_z = sway * 0.08;
                pose.hips_z = -sway * 0.06;

                // Bouncy knees
                const bounce = Math.abs(Math.sin(dp * Math.PI * 12));
                pose.height = bounce * 0.06;
                pose.leftUpperLeg_x = -bounce * 0.1;
                pose.rightUpperLeg_x = -bounce * 0.1;

                // Alternating arm pumps
                const armPhase = Math.sin(dp * Math.PI * 6);
                if (armPhase > 0) {
                    pose.leftUpperArm_z = 1.25 - 1.0;
                    pose.leftLowerArm_z = -0.8;
                    pose.rightUpperArm_z = -1.25 - 0.2;
                    pose.rightLowerArm_z = 0.4;
                } else {
                    pose.leftUpperArm_z = 1.25 + 0.2;
                    pose.leftLowerArm_z = -0.4;
                    pose.rightUpperArm_z = -1.25 + 1.0;
                    pose.rightLowerArm_z = 0.8;
                }

                // Head bob
                pose.head_z = sway * 0.1;
                pose.head_x = Math.sin(dp * Math.PI * 12) * 0.04;

                pose.expr.happy = 0.8 + Math.sin(dp * Math.PI * 4) * 0.2;
            } else {
                // Wind down
                const t = easeInOutSine((p - 0.85) / 0.15);
                pose.expr.happy = 0.8 * (1 - t);
            }
            return pose;
        }
    }
];

/* ============================
   VRM Model Component
   ============================ */
function VRMModel({ url, mousePosition, isDragging, clickTrigger }) {
    const [vrm, setVrm] = useState(null);
    const vrmRef = useRef(null);
    const groupRef = useRef(null);

    // Animation state
    const animState = useRef({
        active: false,
        animIndex: 0,
        startTime: 0,
        lastAnimIndex: -1
    });

    // Smoothed bone values (for lerping)
    const boneCurrent = useRef({});
    
    // Idle blink timer
    const blinkState = useRef({ nextBlink: 2, blinking: false, blinkStart: 0 });

    // Trigger a random animation on click
    useEffect(() => {
        if (clickTrigger > 0) {
            // Pick a random animation, avoid repeating the same one
            let idx;
            do {
                idx = Math.floor(Math.random() * ANIMATIONS.length);
            } while (idx === animState.current.lastAnimIndex && ANIMATIONS.length > 1);

            animState.current = {
                active: true,
                animIndex: idx,
                startTime: Date.now(),
                lastAnimIndex: idx
            };
        }
    }, [clickTrigger]);

    useEffect(() => {
        const loader = new GLTFLoader();
        loader.register((parser) => new VRMLoaderPlugin(parser));

        loader.load(
            url,
            (gltf) => {
                const loadedVrm = gltf.userData.vrm;

                VRMUtils.removeUnnecessaryJoints(gltf.scene);
                gltf.scene.traverse((obj) => {
                    obj.frustumCulled = false;
                });

                loadedVrm.scene.rotation.y = 0;

                // Set initial A-pose
                const leftUpperArm = loadedVrm.humanoid.getNormalizedBoneNode('leftUpperArm');
                const rightUpperArm = loadedVrm.humanoid.getNormalizedBoneNode('rightUpperArm');
                if (leftUpperArm) leftUpperArm.rotation.z = 1.25;
                if (rightUpperArm) rightUpperArm.rotation.z = -1.25;

                setVrm(loadedVrm);
                vrmRef.current = loadedVrm;
            },
            (progress) => console.log('Loading VRM...', 100.0 * (progress.loaded / progress.total), '%'),
            (error) => console.error('Failed to load VRM:', error)
        );
    }, [url]);

    useFrame((state, delta) => {
        if (!vrmRef.current) return;
        const currentVrm = vrmRef.current;
        const time = state.clock.getElapsedTime();

        currentVrm.update(delta);

        // ---- Get bone nodes ----
        const bones = {};
        const boneNames = [
            'hips', 'spine', 'chest', 'upperChest', 'neck', 'head',
            'leftUpperArm', 'leftLowerArm', 'leftHand',
            'rightUpperArm', 'rightLowerArm', 'rightHand',
            'leftUpperLeg', 'leftLowerLeg',
            'rightUpperLeg', 'rightLowerLeg'
        ];
        for (const name of boneNames) {
            bones[name] = currentVrm.humanoid.getNormalizedBoneNode(name);
        }

        // ---- Calculate target pose ----
        const targets = {
            height: 0,
            sceneRotY: 0,
            // Default A-pose values
            leftUpperArm_z: 1.25,
            rightUpperArm_z: -1.25,
        };
        let expressions = {};

        if (animState.current.active) {
            const anim = ANIMATIONS[animState.current.animIndex];
            const elapsed = (Date.now() - animState.current.startTime) / 1000.0;
            const progress = Math.min(elapsed / anim.duration, 1.0);

            if (progress >= 1.0) {
                animState.current.active = false;
            } else {
                const pose = anim.getPose(progress);
                // Merge pose into targets
                for (const [key, val] of Object.entries(pose)) {
                    if (key === 'expr') {
                        expressions = { ...val };
                    } else {
                        targets[key] = val;
                    }
                }
            }
        }

        // ---- Idle animations when not in action ----
        if (!animState.current.active) {
            // Breathing
            const breathe = Math.sin(time * 1.5) * 0.015;
            targets.spine_x = (targets.spine_x || 0) + breathe;
            targets.height = Math.sin(time * 1.5) * 0.008;

            // Subtle arm sway
            targets.leftUpperArm_z = 1.25 + Math.sin(time * 1.2 + 0.5) * 0.02;
            targets.rightUpperArm_z = -1.25 - Math.sin(time * 1.2 + 0.5) * 0.02;

            // Random idle blink
            const blink = blinkState.current;
            if (!blink.blinking) {
                blink.nextBlink -= delta;
                if (blink.nextBlink <= 0) {
                    blink.blinking = true;
                    blink.blinkStart = time;
                    blink.nextBlink = 2 + Math.random() * 4; // Next blink in 2-6s
                }
            }
            if (blink.blinking) {
                const blinkElapsed = time - blink.blinkStart;
                const blinkDuration = 0.15;
                if (blinkElapsed < blinkDuration) {
                    const t = blinkElapsed / blinkDuration;
                    expressions.blink = Math.sin(t * Math.PI); // Close and open
                } else {
                    blink.blinking = false;
                    expressions.blink = 0;
                }
            }
        }

        // ---- Apply targets to bones with smooth lerping ----
        const lerpSpeed = animState.current.active ? 12 : 6;

        // Height
        const curH = boneCurrent.current.height || -1;
        const tgtH = -1 + (targets.height || 0);
        boneCurrent.current.height = lerp(curH, tgtH, lerpSpeed, delta);
        if (groupRef.current) groupRef.current.position.y = boneCurrent.current.height;

        // Scene rotation (for spin)
        if (targets.sceneRotY !== undefined && currentVrm.scene) {
            currentVrm.scene.rotation.y = targets.sceneRotY || 0;
        }

        // Apply bone rotations with lerp
        const boneMapping = {
            spine_x: ['spine', 'x'],
            spine_z: ['spine', 'z'],
            chest_x: ['chest', 'x'],
            head_x: ['head', 'x'],
            head_z: ['head', 'z'],
            hips_z: ['hips', 'z'],
            leftUpperArm_z: ['leftUpperArm', 'z'],
            rightUpperArm_z: ['rightUpperArm', 'z'],
            leftLowerArm_z: ['leftLowerArm', 'z'],
            rightLowerArm_z: ['rightLowerArm', 'z'],
            leftHand_z: ['leftHand', 'z'],
            rightHand_z: ['rightHand', 'z'],
            leftUpperLeg_x: ['leftUpperLeg', 'x'],
            rightUpperLeg_x: ['rightUpperLeg', 'x'],
            leftLowerLeg_x: ['leftLowerLeg', 'x'],
            rightLowerLeg_x: ['rightLowerLeg', 'x'],
        };

        for (const [key, [boneName, axis]] of Object.entries(boneMapping)) {
            const bone = bones[boneName];
            if (!bone) continue;
            const target = targets[key] || 0;
            const curKey = `bone_${key}`;
            const cur = boneCurrent.current[curKey] !== undefined ? boneCurrent.current[curKey] : bone.rotation[axis];
            boneCurrent.current[curKey] = lerp(cur, target, lerpSpeed, delta);
            bone.rotation[axis] = boneCurrent.current[curKey];
        }

        // ---- Head tracking (mouse follow) ----
        if (!isDragging && !animState.current.active) {
            const head = bones.head;
            if (head) {
                const targetRotY = -mousePosition.current.x * 0.6;
                const targetRotX = mousePosition.current.y * 0.3;
                const curHY = boneCurrent.current.headLookY || 0;
                const curHX = boneCurrent.current.headLookX || 0;
                boneCurrent.current.headLookY = lerp(curHY, targetRotY, 4, delta);
                boneCurrent.current.headLookX = lerp(curHX, targetRotX, 4, delta);
                head.rotation.y = boneCurrent.current.headLookY;
                head.rotation.x = (boneCurrent.current.bone_head_x || 0) + boneCurrent.current.headLookX;
            }
        }

        // ---- Apply Expressions ----
        const exprManager = currentVrm.expressionManager || currentVrm.blendShapeProxy;
        if (exprManager) {
            const exprNames = ['happy', 'angry', 'sad', 'relaxed', 'surprised', 'blink',
                               'joy', 'sorrow', 'fun'];
            for (const name of exprNames) {
                const target = expressions[name] || 0;
                const curKey = `expr_${name}`;
                const cur = boneCurrent.current[curKey] || 0;
                boneCurrent.current[curKey] = lerp(cur, target, 8, delta);
                try {
                    exprManager.setValue(name, boneCurrent.current[curKey]);
                } catch(e) { /* expression may not exist */ }
            }
        }
    });

    if (!vrm) return null;

    return (
        <group ref={groupRef} position={[0, -1, 0]}>
            <primitive object={vrm.scene} />
        </group>
    );
}

/* ============================
   ThreeMascot Container
   ============================ */
export default function ThreeMascot({ isDragging, clickTrigger }) {
    const mousePosition = useRef({ x: 0, y: 0 });

    useEffect(() => {
        const onMouseMove = (e) => {
            mousePosition.current = {
                x: (e.clientX / window.innerWidth) * 2 - 1,
                y: -(e.clientY / window.innerHeight) * 2 + 1
            };
        };
        window.addEventListener('mousemove', onMouseMove);
        return () => window.removeEventListener('mousemove', onMouseMove);
    }, []);

    return (
        <div style={{ width: '100%', height: '100%', pointerEvents: 'none' }}>
            <Canvas camera={{ position: [0, 0.6, -3.2], fov: 32 }}>
                <ambientLight intensity={1.5} />
                <directionalLight position={[1, 1, -1]} intensity={2} />
                <directionalLight position={[-1, 1, -1]} intensity={1} />
                
                <React.Suspense fallback={null}>
                    <VRMModel url="/mascot.vrm" mousePosition={mousePosition} isDragging={isDragging} clickTrigger={clickTrigger} />
                </React.Suspense>
            </Canvas>
        </div>
    );
}
