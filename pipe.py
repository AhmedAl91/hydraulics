
from fittings import K_VALUES                # resistance coefficient library
import math                                  # for basic mathematic operations
# import matplotlib.pyplot as plt              # for plotting system curve
from conduit import Conduit
from data_classes import HydraulicState, HydraulicResult, DownstreamBoundary

from constants import G, NU

class Pipe(Conduit):
    def __init__(self, diameter, roughness=0.0, **kwargs):
        
        super().__init__(**kwargs)

        self.diameter = diameter
        self.max_depth = diameter
        self.radius = diameter / 2
        self.roughness = roughness

    def theta(self, depth):
        if depth <= 0:
            return 0.0
        
        if depth >= self.diameter:
            return 2 * math.pi
        
        return 2 * math.acos((self.radius - depth) / self.radius)

    def area(self, depth, x=0.0):
        theta = self.theta(depth)

        return self.radius**2 / 2 * (theta - math.sin(theta))

    def wetted_perimeter(self, depth, x=0.0):
        theta = self.theta(depth)

        return self.radius * theta

    def top_width(self, depth, x=0.0):
        theta = self.theta(depth)

        return 2 * self.radius * math.sin(theta / 2)

    def hydraulic_diameter(self, depth, x=0.0):
        return 4 * self.hydraulic_radius(depth, x)

    def friction_factor_filled(self, flow, x=0.0):
        if flow == 0:
            return 0.0
        
        depth = self.diameter

        V = self.velocity(flow, depth, x)

        Re = V * self.diameter / NU

		# Darcy friction factor using Swamee-Jain approximation

		# Laminar flow
        if Re < 2_300:
            return 64 / Re

        # Turbulent
        return 0.25 / (math.log10(self.roughness / (3.7 * self.diameter) + 5.74 / Re**0.9 ) ** 2)

    def k_value(self, fitting):
        if fitting["k_value"] is None:
            return K_VALUES[fitting["type"]]
        
        return fitting["k_value"]

    def total_k_values(self):
        return sum(self.k_value(fitting) for fitting in self.fittings)

    def headloss_filled(self, flow):
        # head_loss = friction_loss + fittings_loss 
        depth = self.diameter

        V = self.velocity(flow, depth)
        f = self.friction_factor_filled(flow, depth)
        K = self.total_k_values()

        friction_loss = f * self.length / self.diameter * V**2 / (2 * G)

        fittings_loss = K * V**2 / (2 * G)


        print(f"Solving pipe head loss for {self.id}:")
        print(f"Flow: {flow:.3f} m³/s")
        print(f"Friction losses: {friction_loss:.3f} m")
        print(f"Minor losses:   {fittings_loss:.3f} m")
        print(f"Total losses:   {friction_loss + fittings_loss:.4f} m")
        print("-----------------------------")

        return friction_loss + fittings_loss

    def max_depth_passed(self, flow, depth, x, energy_grade):
        
        print("Surcharge event.") 

        return {
            "status": "surcharge_event",
            "flow": flow,
            "position": x,
            "depth": depth,
            "energy_grade": energy_grade
        }
    
    def solve_upstream(self, downstream_state):
        # NOTE this all needs superseding by the standard step solver method
        
        # Fetch the downstream state
        flow = downstream_state.flow
        crown = self.downstream_invert + self.diameter
        hydraulic_grade = downstream_state.hydraulic_grade
        velocity = self.velocity(flow, self.diameter)
        velocity_head = velocity ** 2 / (2*G)

        # -------------------------------------------------
        # 1. Pressurised outlet
        # -------------------------------------------------
        if hydraulic_grade >= crown: 
            print("CASE 1")
            # NOTE This is a simplified assumption as the flow may transition to partial flow upstream, will need to do another check upstream
            # Pipe is surcharged/pressurised
            head_loss = self.headloss_filled(flow)
            # EGL up = EGL down + head_loss
            # HGL = EGL - velocity head
            hydraulic_result = HydraulicResult(
                upstream_state=HydraulicState(
                    regime="pressurised",
                    flow=flow,
                    depth=self.diameter,
                    energy_grade=downstream_state.energy_grade + head_loss,
                    hydraulic_grade=downstream_state.energy_grade - velocity_head,
                    velocity=velocity,
                ),
                head_loss=head_loss,
            )

        # -------------------------------------------------
        # 2. Free-surface outlet
        # -------------------------------------------------
        # NOTE this needs the most rework:
        # a) if the freeboard is estimated as -ve during a GVF profile, then the pipe is actually surcharged and the method should
        #  return a boolean to state re-running the calc as surcharged/pressurised

        # b) if the GVF profile determines a Fr approaching 1 then it should return a boolean for a regime boundary
        # and instead call solve_downstream()
        #                   critical
        #                     │
        #                     ▼
        # upstream  ───────────●────────── downstream

        #     supercritical →       OR       ← subcritical

        # class GVFStatus(Enum):
        #   COMPLETE = "complete"
        #   SURCHARGED = "surcharged"
        #   CRITICAL_CONTROL = "critical_control"

        # profile = self.gvf_profile_by_x(
        #     flow,
        #     downstream_specific_energy,
        # )

        # if profile.status == GVFStatus.SURCHARGED:
        #     # Part-full assumption failed.
        #     # Re-evaluate using full-pipe hydraulics.
        #     ...

        # elif profile.status == GVFStatus.CRITICAL_CONTROL:
        #     # Downstream-controlled subcritical solution
        #     # cannot propagate farther upstream.
        #     ...
        else:
            if hydraulic_grade <= self.downstream_invert:
                print("CASE 2", hydraulic_grade, self.downstream_invert)
                # Free outlet - downstream receiving level does not control the conduit.
                # NOTE this is a simplified model.
                # Approximate the downstream specific energy as Ec + (S0 - Sf).Δx
                # Where Δx is assumed as 0.01 of the pipe length.
                yc = self.critical_depth(flow)
                Ec = self.specific_energy(flow, yc)
                downstream_specific_energy = Ec + (self.slope - self.manning_friction_slope(flow, yc)) * (0.01 * self.length)
            else:
                print("CASE 3")
                # Connected outlet - downstream hydraulic state controls the conduit.
                tailwater_depth = hydraulic_grade - self.downstream_invert
                downstream_specific_energy = self.specific_energy(flow, tailwater_depth)

            # Partially filled pipe: Solve GVF by Δx
            regime, depth, energy_grade, hydraulic_grade, velocity, head_loss = self.dy_dx_integration(flow, downstream_specific_energy)
            # EGL and HGL propagate upstream
            hydraulic_result = HydraulicResult(
                upstream_state=HydraulicState(
                    regime=regime,
                    flow=flow,
                    depth=depth,
                    energy_grade=energy_grade,
                    hydraulic_grade=hydraulic_grade,
                    velocity=velocity,
                ),
                head_loss=head_loss,
            )

        return hydraulic_result